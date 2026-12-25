# -*- coding: utf-8 -*-
"""
hybrid_assets.py - بازسازی فرمول و جدول صفحات پرچم‌خورده‌ی konkur_archive.db

روش ترکیبی (منابع متن‌باز، بدون API):
  فرمول : برش ناحیه‌ی فرمول از PDF -> pix2text-mfr (ONNX، MIT) -> LaTeX
          مدل‌ها از مخزن Fanfulla/OCR-buddy (مسیر public/models) دریافت می‌شوند.
  جدول  : img2table خطوط جدول را پیدا می‌کند (بدون مدل)؛
          متن سلول‌ها از خطوط OCR موجود در lines_json و جعبه‌هایشان پر می‌شود.

ایمنی و منابع:
  - فقط صفحات needs_formula_ocr / needs_table_ocr پردازش می‌شوند.
  - اولویت پردازش پایین (Below Normal) و تعداد رشته‌ی CPU محدود.
  - سقف حافظه‌ی CUDA روی --gpu-mem-mb.
  - پایش دمای GPU با nvidia-smi؛ اگر به حد برسد، مکث می‌کند.
  - مکث کوتاه بین هر آیتم برای جلوگیری از اشغال مداوم GPU.
  - ذخیره‌ی پیشرفت در جدول asset_results؛ اجرای مجدد از همان جا ادامه می‌دهد.
  - هیچ ستون یا داده‌ی اصلی بازنویسی نمی‌شود (فقط جدول‌های جدید و text_hybrid).

دستورها:
  probe   ساختار دیتابیس و تطابق PDFها را بررسی و گزارش می‌کند (بدون پردازش)
  run     پردازش (قابل ادامه)
  apply   نوشتن نتایج در ستون pages.text_hybrid
  report  گزارش پیشرفت
"""

import argparse
import datetime as dt
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL_BASE = "https://github.com/Fanfulla/OCR-buddy/raw/main/public/models/"
MODEL_FILES = {
    "mfr_encoder.onnx": 15_000_000,   # حدود 23 MB
    "mfr_decoder.onnx": 20_000_000,   # حدود 30 MB
    "mfr_tokenizer.json": 10_000,     # حدود 39 KB
}
# SHA-256 فایل‌های تست‌شده (از public/models همان مخزن). اگر نخواند، فایل رد می‌شود.
MODEL_SHA256 = {
    "mfr_encoder.onnx": "5e5141ed5f6e05851b1a38b6df85fe17c1dcb779358729fa707f9ee36b7b9dd9",
    "mfr_decoder.onnx": "fd0f92d7a012f3dae41e1ac79421aea0ea888b5a66cb3f9a004e424f82f3daed",
    "mfr_tokenizer.json": "3e2ab757277d22639bec28c9d7972e352d3d1dba223051fa674002dc5ab64df3",
}
RESULT_TABLE = "asset_results"
DONE_STATUSES = ("ok", "empty", "degenerate", "no_grid", "skipped_small")
FORMULA_START, EOS = 2, 2
MAX_TOKENS, REPEAT_LIMIT = 256, 12
MODEL_SIZE = 384


# ---------------------------------------------------------------- utilities
def log(msg):
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


def lower_priority():
    try:
        if os.name == "nt":
            import ctypes
            BELOW_NORMAL = 0x00004000
            k32 = ctypes.windll.kernel32
            k32.SetPriorityClass(k32.GetCurrentProcess(), BELOW_NORMAL)
        else:
            os.nice(10)
    except Exception as exc:  # پیشرفت نباید به خاطر اولویت متوقف شود
        log(f"هشدار: تغییر اولویت انجام نشد: {exc}")


def gpu_temperature():
    """دمای GPU به درجه سانتی‌گراد یا None اگر nvidia-smi در دسترس نیست."""
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, **kwargs,
        ).stdout.strip()
        return int(out.splitlines()[0])
    except Exception:
        return None


def nfc(s):
    return unicodedata.normalize("NFC", str(s)).strip()


def sha256_of(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_models(models_dir):
    models_dir.mkdir(parents=True, exist_ok=True)
    for name, min_size in MODEL_FILES.items():
        target = models_dir / name
        want = MODEL_SHA256.get(name)
        if target.exists() and target.stat().st_size >= min_size and (not want or sha256_of(target) == want):
            continue
        log(f"دانلود مدل {name} ...")
        tmp = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(MODEL_BASE + name, timeout=120) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        if tmp.stat().st_size < min_size:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"فایل {name} کامل دریافت نشد")
        if want and sha256_of(tmp) != want:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"هش فایل {name} با نسخه‌ی تست‌شده یکی نیست؛ دانلود رد شد")
        tmp.replace(target)
    log("مدل‌های فرمول آماده‌اند.")


def parse_json(text):
    if text is None or text == "":
        return None
    if isinstance(text, (list, dict)):
        return text
    try:
        return json.loads(text)
    except Exception:
        return None


def to_xyxy(box):
    """جعبه را به (x1,y1,x2,y2) تبدیل می‌کند. فرمت‌های رایج را پشتیبانی می‌کند."""
    if box is None:
        return None
    if isinstance(box, dict):
        for keys in (("x1", "y1", "x2", "y2"), ("left", "top", "right", "bottom"),
                     ("x0", "y0", "x1", "y1")):
            if all(k in box for k in keys):
                return tuple(float(box[k]) for k in keys)
        return None
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            x1, y1, x2, y2 = (float(v) for v in box)
        except (TypeError, ValueError):
            return None
        if x2 < x1 or y2 < y1:  # احتمالاً فرمت x,y,w,h
            x2, y2 = x1 + x2, y1 + y2
        return (x1, y1, x2, y2)
    return None


def item_label(item):
    for k in ("label", "type", "kind", "category", "role"):
        if isinstance(item, dict) and k in item:
            return str(item[k]).lower()
    return ""


def item_box(item):
    if isinstance(item, dict):
        for k in ("box", "bbox", "xyxy", "rect"):
            if k in item:
                return to_xyxy(item[k])
        return to_xyxy({k: item[k] for k in item if k in ("x1", "y1", "x2", "y2")}) or None
    return None


def assets_list(raw):
    """assets_json را به فهرست (index, item) تبدیل می‌کند؛ هم فهرست و هم dict-of-lists."""
    data = parse_json(raw)
    if data is None:
        return []
    if isinstance(data, dict):
        out, i = [], 0
        for label, items in data.items():
            for it in (items or []):
                if isinstance(it, dict) and "label" not in it:
                    it = dict(it, label=label)
                out.append((i, it))
                i += 1
        return out
    return list(enumerate(data))


def lines_of(raw):
    data = parse_json(raw)
    if not isinstance(data, list):
        return []
    res = []
    for ln in data:
        if not isinstance(ln, dict):
            continue
        box = to_xyxy(ln.get("box") or ln.get("bbox"))
        text = ln.get("text") or ""
        if box and text:
            res.append((box, text))
    return res


# ---------------------------------------------------------------- PDF index
def build_pdf_index(root):
    index = {}
    for p in Path(root).rglob("*"):
        if p.suffix.lower() == ".pdf" and p.is_file() and "konkur_archive" not in str(p).lower():
            index.setdefault(nfc(p.name).lower(), p)
            index.setdefault(nfc(p.stem).lower(), p)
    return index


def resolve_pdf(book_row, book_cols, pdf_index):
    for col in ("file_path", "path", "pdf_path", "file", "filepath", "source", "file_name",
                "filename", "name", "title"):
        if col in book_cols:
            val = book_row[book_cols[col]]
            if not val:
                continue
            p = Path(str(val))
            if p.suffix.lower() == ".pdf" and p.exists():
                return p
            key = nfc(p.name).lower()
            if key in pdf_index:
                return pdf_index[key]
            if nfc(p.stem).lower() in pdf_index:
                return pdf_index[nfc(p.stem).lower()]
    return None


# ---------------------------------------------------------------- formula model
class FormulaModel:
    def __init__(self, models_dir, provider, gpu_mem_mb):
        import numpy as np
        import onnxruntime as ort

        from PIL import Image

        self.np = np
        self.Image = Image
        available = ort.get_available_providers()
        if provider == "cuda" and "CUDAExecutionProvider" in available:
            providers = [
                ("CUDAExecutionProvider", {
                    "device_id": "0",
                    "gpu_mem_limit": str(int(gpu_mem_mb) * 1024 * 1024),
                    "arena_extend_strategy": "kSameAsRequested",
                }),
                "CPUExecutionProvider",
            ]
        elif provider == "dml" and "DmlExecutionProvider" in available:
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
        else:
            providers = ["CPUExecutionProvider"]
        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        so.inter_op_num_threads = 1
        self.enc = ort.InferenceSession(str(models_dir / "mfr_encoder.onnx"), so, providers=providers)
        self.dec = ort.InferenceSession(str(models_dir / "mfr_decoder.onnx"), so, providers=providers)
        self.enc_in = self.enc.get_inputs()[0].name
        self.active = self.enc.get_providers()
        self._load_tokenizer(models_dir / "mfr_tokenizer.json")

    def _load_tokenizer(self, path):
        data = json.loads(path.read_text(encoding="utf-8"))
        self.pieces = {}
        for piece, idx in data["model"]["vocab"].items():
            self.pieces[idx] = piece
        self.special = {t["id"] for t in data.get("added_tokens", []) if t.get("special")}
        bs = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
        cs = bs[:]
        n = 0
        for b in range(256):
            if b not in bs:
                bs.append(b)
                cs.append(256 + n)
                n += 1
        self.byte_inv = {chr(c): b for b, c in zip(bs, cs)}

    def decode(self, ids):
        s = "".join(self.pieces.get(i, "") for i in ids if i not in self.special)
        data = bytes(self.byte_inv[ch] for ch in s if ch in self.byte_inv)
        return data.decode("utf-8", "replace").strip()

    def preprocess(self, img):
        im = img.convert("RGB").resize((MODEL_SIZE, MODEL_SIZE), self.Image.BILINEAR)
        a = self.np.asarray(im, dtype=self.np.float32) / 255.0
        a = (a - 0.5) / 0.5
        return a.transpose(2, 0, 1)[None]

    def recognize(self, img):
        """خروجی: (latex, status) با status ∈ {ok, empty, degenerate}."""
        np = self.np
        ehs = self.enc.run(None, {self.enc_in: self.preprocess(img)})[0]
        ids, repeats, degenerate = [FORMULA_START], 1, False
        for _ in range(MAX_TOKENS):
            logits = self.dec.run(None, {
                "input_ids": np.array([ids], dtype=np.int64),
                "encoder_hidden_states": ehs,
            })[0]
            nxt = int(np.argmax(logits[0, -1]))
            if nxt == EOS:
                break
            repeats = repeats + 1 if nxt == ids[-1] else 1
            if repeats >= REPEAT_LIMIT:
                degenerate = True
                break
            ids.append(nxt)
        text = self.decode(ids[1:])
        if degenerate:
            return text, "degenerate"
        return (text, "ok") if text else ("", "empty")


# ---------------------------------------------------------------- table logic
def table_grids(png_path):
    """ساختار جدول‌های خطدار را با img2table پیدا می‌کند."""
    from img2table.document import Image as Img2Image

    doc = Img2Image(str(png_path))
    tables = doc.extract_tables(ocr=None, implicit_rows=True, borderless_tables=False)
    grids = []
    for tb in tables:
        rows = []
        content = tb.content or {}
        for r in sorted(content):
            cells = content[r]
            rows.append([(c.bbox.x1, c.bbox.y1, c.bbox.x2, c.bbox.y2) for c in cells])
        grids.append(rows)
    return grids


def fill_grid(grid, crop_lines):
    """متن خطوط OCR را به سلول‌های جدول نسبت می‌دهد (مختصات کراپ)."""
    table = []
    for row in grid:
        out_row = []
        for (x1, y1, x2, y2) in row:
            texts = []
            for (lx1, ly1, lx2, ly2), text in crop_lines:
                cx, cy = (lx1 + lx2) / 2, (ly1 + ly2) / 2
                if x1 <= cx <= x2 and y1 <= cy <= y2:
                    texts.append((cy, -cx, text))
            texts.sort()
            out_row.append(" ".join(t for _, _, t in texts).strip())
        table.append(out_row)
    return table


def md_table(rows):
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    norm = [r + [""] * (width - len(r)) for r in rows]
    norm = [[c.replace("|", "/").replace("\n", " ") for c in r] for r in norm]
    lines = ["| " + " | ".join(norm[0]) + " |", "|" + " --- |" * width]
    for r in norm[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


# ---------------------------------------------------------------- database
def ensure_schema(con):
    con.execute(f"""CREATE TABLE IF NOT EXISTS {RESULT_TABLE} (
        book_id INTEGER, page_num INTEGER, kind TEXT, idx INTEGER,
        bbox TEXT, status TEXT, content TEXT, error TEXT, updated_at TEXT,
        PRIMARY KEY (book_id, page_num, kind, idx))""")
    con.commit()


def columns(con, table):
    return {r[1]: i for i, r in enumerate(con.execute(f"PRAGMA table_info({table})"))}


def flagged_pages(con, kinds):
    pcols = columns(con, "pages")
    clauses = []
    if "formula" in kinds:
        clauses.append("needs_formula_ocr = 1" if "needs_formula_ocr" in pcols
                       else "assets_json LIKE '%formula%'")
    if "table" in kinds:
        clauses.append("needs_table_ocr = 1" if "needs_table_ocr" in pcols
                       else "assets_json LIKE '%table%'")
    where = " OR ".join(clauses) if clauses else "1=0"
    sql = (f"SELECT book_id, page_num, width, height, assets_json, lines_json "
           f"FROM pages WHERE {where} ORDER BY book_id, page_num")
    return con.execute(sql).fetchall()


def done_keys(con):
    return {(b, p, k, i) for b, p, k, i, st in
            con.execute(f"SELECT book_id, page_num, kind, idx, status FROM {RESULT_TABLE}")
            if st in DONE_STATUSES}


def save(con, book_id, page_num, kind, idx, bbox, status, content="", error=""):
    con.execute(
        f"""INSERT OR REPLACE INTO {RESULT_TABLE}
            (book_id, page_num, kind, idx, bbox, status, content, error, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
        (book_id, page_num, kind, idx, json.dumps(bbox) if bbox else None, status,
         content or "", error or "", dt.datetime.now().isoformat(timespec="seconds")))


# ---------------------------------------------------------------- commands
def cmd_probe(args):
    db = sqlite3.connect(args.db)
    table_names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    log(f"جدول‌های دیتابیس: {table_names}")
    pcols = columns(db, "pages")
    bcols = columns(db, "books")
    log(f"ستون‌های pages: {list(pcols)}")
    log(f"ستون‌های books: {list(bcols)}")
    rows = flagged_pages(db, ("formula", "table"))
    log(f"صفحات پرچم‌خورده: {len(rows)}")
    n_form = n_tab = 0
    sample_asset = sample_lines = None
    overflow = 0
    for book_id, page_num, w, h, aj, lj in rows:
        for _, it in assets_list(aj):
            lab = item_label(it)
            box = item_box(it)
            if lab.startswith("formula"):
                n_form += 1
            elif lab.startswith("table"):
                n_tab += 1
            else:
                continue
            if box and w and box[2] > float(w) * 1.02:
                overflow += 1
            if sample_asset is None:
                sample_asset = it
        if sample_lines is None:
            ls = lines_of(lj)
            if ls:
                sample_lines = (w, h, ls[0])
    log(f"ناحیه‌ی فرمول: {n_form} | ناحیه‌ی جدول: {n_tab}")
    log(f"نمونه‌ی یک ناحیه: {json.dumps(sample_asset, ensure_ascii=False)[:300] if sample_asset else 'پیدا نشد'}")
    if sample_lines:
        log(f"نمونه‌ی یک خط OCR (عرض، ارتفاع، (جعبه، متن)): {sample_lines}")
    if overflow:
        log(f"هشدار: {overflow} ناحیه از عرض صفحه بیرون‌زده‌اند؛ واحد مختصات را بررسی کنید.")
    if args.pdf_root:
        idx = build_pdf_index(args.pdf_root)
        total = resolved = 0
        missing = []
        for row in db.execute("SELECT * FROM books"):
            total += 1
            pdf = resolve_pdf(row, bcols, idx)
            if pdf:
                resolved += 1
            else:
                missing.append(str(row[bcols[next(iter(bcols))]])[:60])
        log(f"PDF پیدا شد برای {resolved} از {total} کتاب")
        for m in missing[:10]:
            log(f"  بدون PDF: {m}")
    log("probe تمام شد. اگر نتیجه‌ها درست بود، run را اجرا کنید.")


def cmd_run(args):
    lower_priority()
    models_dir = Path(args.models_dir) if args.models_dir else HERE / "models"
    download_models(models_dir)
    db = sqlite3.connect(args.db, timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    ensure_schema(db)
    bcols = columns(db, "books")
    pdf_index = build_pdf_index(args.pdf_root)
    book_pdf = {}
    id_col = bcols.get("id", 0)
    for row in db.execute("SELECT * FROM books"):
        book_pdf[row[id_col]] = resolve_pdf(row, bcols, pdf_index)
    kinds = set(args.kinds.split(","))
    done = done_keys(db)
    pages = flagged_pages(db, kinds)
    log(f"صفحات پرچم‌خورده: {len(pages)} | کلیدهای انجام‌شده: {len(done)}")

    formula = None
    if "formula" in kinds:
        formula = FormulaModel(models_dir, args.provider, args.gpu_mem_mb)
        log(f"موتور فرمول روی: {formula.active}")

    work = Path(args.work_dir) if args.work_dir else Path(args.db).parent / "_hybrid_work"
    work.mkdir(parents=True, exist_ok=True)
    tmp_png = work / "crop.png"
    from PIL import Image
    import pymupdf

    started = time.time()
    deadline = started + args.max_hours * 3600 if args.max_hours else None
    count = 0
    stats = {}
    cur_book, doc = None, None
    try:
        for book_id, page_num, w, h, aj, lj in pages:
            if deadline and time.time() > deadline:
                log("به سقف زمان رسیدیم؛ توقف امن.")
                break
            if args.limit and count >= args.limit:
                break
            pdf = book_pdf.get(book_id)
            items = [(i, it) for i, it in assets_list(aj)
                     if (item_label(it).startswith("formula") and "formula" in kinds)
                     or (item_label(it).startswith("table") and "table" in kinds)]
            items = [(i, it) for i, it in items
                     if (book_id, page_num, "formula" if item_label(it).startswith("formula") else "table", i)
                     not in done]
            if not items:
                continue
            if pdf is None:
                for i, it in items:
                    kind = "formula" if item_label(it).startswith("formula") else "table"
                    save(db, book_id, page_num, kind, i, item_box(it), "error", error="PDF پیدا نشد")
                db.commit()
                continue
            if book_id != cur_book:
                if doc is not None:
                    doc.close()
                doc = pymupdf.open(str(pdf))
                cur_book = book_id
            pi = page_num - args.page_base
            if pi < 0 or pi >= len(doc):
                for i, it in items:
                    kind = "formula" if item_label(it).startswith("formula") else "table"
                    save(db, book_id, page_num, kind, i, item_box(it), "error", error="شماره صفحه خارج از PDF")
                db.commit()
                continue
            page = doc[pi]
            W, H = (float(w), float(h)) if (w and h) else (page.rect.width, page.rect.height)
            zoom = args.zoom
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom * W / page.rect.width,
                                                        zoom * H / page.rect.height), alpha=False)
            page_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            page_lines = [((x1 * zoom, y1 * zoom, x2 * zoom, y2 * zoom), t)
                          for (x1, y1, x2, y2), t in lines_of(lj)]

            for i, it in items:
                kind = "formula" if item_label(it).startswith("formula") else "table"
                box = item_box(it)
                key = f"{book_id}:{page_num}:{kind}:{i}"
                try:
                    if not box:
                        save(db, book_id, page_num, kind, i, None, "error", error="جعبه ندارد")
                        continue
                    x1, y1, x2, y2 = (v * zoom for v in box)
                    if (x2 - x1) < 8 * zoom or (y2 - y1) < 8 * zoom:
                        save(db, book_id, page_num, kind, i, box, "skipped_small")
                        continue
                    pad = 6 * zoom
                    crop_box = (max(0, int(x1 - pad)), max(0, int(y1 - pad)),
                                min(pix.width, int(x2 + pad)), min(pix.height, int(y2 + pad)))
                    crop = page_img.crop(crop_box)
                    if kind == "formula":
                        latex, status = formula.recognize(crop)
                        save(db, book_id, page_num, kind, i, box, status, content=latex)
                    else:
                        crop.save(tmp_png)
                        grids = table_grids(tmp_png)
                        if not grids:
                            status = "no_grid"
                            save(db, book_id, page_num, kind, i, box, status)
                        else:
                            status = "ok"
                            ox, oy = crop_box[0], crop_box[1]
                            crop_lines = [((lx1 - ox, ly1 - oy, lx2 - ox, ly2 - oy), t)
                                          for (lx1, ly1, lx2, ly2), t in page_lines
                                          if x1 - 2 <= (lx1 + lx2) / 2 <= x2 + 2
                                          and y1 - 2 <= (ly1 + ly2) / 2 <= y2 + 2]
                            tables = []
                            for grid in grids:
                                # مختصات سلول‌ها در کراپ است؛ خطوط هم در همان فضا هستند
                                tables.append(fill_grid(grid, crop_lines))
                            save(db, book_id, page_num, kind, i, box, "ok",
                                 content=json.dumps(tables, ensure_ascii=False))
                    stat_key = (kind, status)
                    stats[stat_key] = stats.get(stat_key, 0) + 1
                except Exception as exc:  # یک آیتم خراب نباید کل اجرا را متوقف کند
                    save(db, book_id, page_num, kind, i, box, "error", error=str(exc)[:300])
                    log(f"خطا در {key}: {exc}")
                count += 1
                if count % 10 == 0:
                    db.commit()
                if count % 25 == 0:
                    rate = count / max(time.time() - started, 1)
                    log(f"پیشرفت: {count} آیتم | {rate * 3600:.0f} آیتم/ساعت | {stats}")
                    temp = gpu_temperature()
                    while temp is not None and temp >= args.gpu_temp_limit:
                        log(f"دمای GPU {temp}°C؛ مکث ۶۰ ثانیه‌ای")
                        db.commit()
                        time.sleep(60)
                        temp = gpu_temperature()
                if args.pause:
                    time.sleep(args.pause)
            db.commit()
    except KeyboardInterrupt:
        log("توقف با Ctrl+C؛ پیشرفت ذخیره شد.")
    finally:
        db.commit()
        if doc is not None:
            doc.close()
        for p in (tmp_png,):
            try:
                p.unlink()
            except OSError:
                pass
    log(f"پایان اجرا: {count} آیتم در {(time.time() - started) / 60:.1f} دقیقه | {stats}")
    cmd_report(args)


def cmd_apply(args):
    db = sqlite3.connect(args.db, timeout=60)
    pcols = columns(db, "pages")
    if "text_hybrid" not in pcols:
        db.execute("ALTER TABLE pages ADD COLUMN text_hybrid TEXT")
    base = "clean_text" if "clean_text" in pcols else "text"
    rows = db.execute(f"""SELECT r.book_id, r.page_num, r.kind, r.idx, r.status, r.content, p.{base}
                          FROM {RESULT_TABLE} r JOIN pages p
                          ON p.book_id = r.book_id AND p.page_num = r.page_num
                          WHERE r.status = 'ok' ORDER BY r.book_id, r.page_num, r.kind, r.idx""").fetchall()
    sections = {}
    base_text = {}
    for book_id, page_num, kind, idx, status, content, base_val in rows:
        base_text[(book_id, page_num)] = base_val or ""
        if kind == "formula":
            sections.setdefault((book_id, page_num), []).append(f"[فرمول] ${content}$")
        else:
            for tb in json.loads(content or "[]"):
                sections.setdefault((book_id, page_num), []).append(md_table(tb))
    n = 0
    for key, parts in sections.items():
        txt = base_text[key] + "\n" + "\n".join(parts)
        db.execute("UPDATE pages SET text_hybrid = ? WHERE book_id = ? AND page_num = ?",
                   (txt, key[0], key[1]))
        n += 1
    db.commit()
    log(f"text_hybrid برای {n} صفحه نوشته شد (متن اصلی دست‌نخورده است).")


def cmd_report(args):
    db = sqlite3.connect(args.db, timeout=60)
    ensure_schema(db)
    rows = db.execute(f"SELECT kind, status, COUNT(*) FROM {RESULT_TABLE} GROUP BY kind, status").fetchall()
    log("گزارش نتایج:")
    for kind, status, n in rows:
        log(f"  {kind:8s} {status:14s} {n}")
    if not rows:
        log("  هنوز نتیجه‌ای ثبت نشده است.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["probe", "run", "apply", "report"])
    ap.add_argument("--db", required=True, help="مسیر konkur_archive.db")
    ap.add_argument("--pdf-root", default="", help="پوشه‌ای که PDFهای کتاب‌ها در آن هستند")
    ap.add_argument("--models-dir", default="", help="پیش‌فرض: کنار اسکریپت/models")
    ap.add_argument("--work-dir", default="", help="پوشه‌ی موقت (پیش‌فرض کنار DB)")
    ap.add_argument("--kinds", default="formula,table", help="formula,table")
    ap.add_argument("--provider", default="cuda", choices=["cuda", "dml", "cpu"])
    ap.add_argument("--gpu-mem-mb", type=int, default=1536, help="سقف VRAM برای ONNX")
    ap.add_argument("--gpu-temp-limit", type=int, default=80)
    ap.add_argument("--zoom", type=float, default=2.0, help="بزرگنمایی برش نسبت به فضای OCR")
    ap.add_argument("--pause", type=float, default=0.15, help="مکث بین آیتم‌ها (ثانیه)")
    ap.add_argument("--limit", type=int, default=0, help="حداکثر آیتم در این اجرا (۰ = بدون محدودیت)")
    ap.add_argument("--max-hours", type=float, default=0, help="حداکثر ساعت اجرا (۰ = بدون محدودیت)")
    ap.add_argument("--page-base", type=int, default=1, help="شماره‌ی اولین صفحه‌ی PDF در DB")
    args = ap.parse_args()

    if args.command == "probe":
        cmd_probe(args)
    elif args.command == "run":
        if not args.pdf_root:
            sys.exit("برای run باید --pdf-root داده شود.")
        cmd_run(args)
    elif args.command == "apply":
        cmd_apply(args)
    else:
        cmd_report(args)


if __name__ == "__main__":
    main()
