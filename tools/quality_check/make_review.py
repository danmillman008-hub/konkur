#!/usr/bin/env python3
"""
نمونه‌ی طلایی برای سنجش دقت konkur_questions.db

کار این اسکریپت:
  1. از بانک، یک نمونه‌ی تصادفی (ثابت با seed) از سؤال‌ها برمی‌دارد؛ نیمی از سؤال‌های پرچم‌خورده و نیمی بدون پرچم.
  2. برای هر سؤال، صفحه‌های PDF منبع را رندر می‌کند (اگر PDF پیدا شود).
  3. یک فایل HTML می‌سازد که تصویر صفحه و متن استخراج‌شده را کنار هم نشان می‌دهد.
     شما هر سؤال را «درست / متن خراب / سؤال ناقص / گزینه ناقص / نامشخص» علامت می‌زنید
     و با دکمه‌ی «ذخیره CSV» نتیجه را می‌گیرید.

اجرا (ویندوز):
  python make_review.py --db "F:\\کنکور\\konkur_questions.db" --pdf-root "F:\\کنکور" --out review
  بعد review\\review.html را در مرورگر باز کنید.

نکته: شماره‌ی صفحه‌ی DB به‌صورت پیش‌فرض با شماره‌ی صفحه‌ی PDF یکی فرض شده است
(--page-base). اگر تصویر صفحه با متن نمی‌خواند، همین مقدار را تغییر دهید.
"""
import argparse
import csv
import html
import json
import random
import re
import sqlite3
import unicodedata
from pathlib import Path


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def pdf_index(root):
    idx = {}
    if root and Path(root).exists():
        for p in Path(root).rglob("*.pdf"):
            idx.setdefault(nfc(p.name).lower(), p)
    return idx


def draw_sample(con, n, seed):
    con.row_factory = sqlite3.Row
    flagged = [dict(r) for r in con.execute(
        "SELECT * FROM questions WHERE needs_review = 1 ORDER BY id")]
    clean = [dict(r) for r in con.execute(
        "SELECT * FROM questions WHERE needs_review = 0 ORDER BY id")]
    rnd = random.Random(seed)
    half = n // 2
    return rnd.sample(flagged, half) + rnd.sample(clean, n - half)


def render_pages(pdf_path, pages, out_dir, book_id, zoom, page_base):
    import pymupdf
    paths = []
    doc = pymupdf.open(str(pdf_path))
    for pg in pages:
        idx = pg - page_base
        if idx < 0 or idx >= doc.page_count:
            continue
        target = out_dir / f"{book_id}_p{pg}.png"
        if not target.exists():
            pix = doc[idx].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            pix.save(str(target))
        paths.append((pg, target))
    doc.close()
    return paths


HTML_HEAD = """<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<title>بازبینی نمونه‌ی طلایی</title>
<style>
body{font-family:Tahoma,Arial,sans-serif;margin:16px;background:#f6f6f6;color:#222}
.q{background:#fff;border:1px solid #ccc;border-radius:6px;padding:12px;margin:14px 0}
.meta{color:#555;font-size:13px;margin-bottom:6px}
.pages img{max-width:100%;border:1px solid #bbb;margin:4px 0;display:block}
.text{white-space:pre-wrap;background:#fafafa;border:1px dashed #ddd;padding:8px;font-size:15px;line-height:1.8}
.noimg{color:#a00;font-size:13px}
.verdict label{margin-left:12px}
textarea{width:100%;height:42px}
#bar{position:sticky;top:0;background:#fff;padding:8px;border-bottom:1px solid #ccc;z-index:5}
</style></head><body>
<div id="bar"><b>بازبینی نمونه‌ی طلایی</b> — <span id="count">0</span> از __N__ علامت خورده.
<button onclick="exportCsv()">ذخیره CSV</button></div>
"""

HTML_TAIL = """<script>
const OPTIONS=["درست","متن خراب","سؤال ناقص یا ترکیبی","گزینه‌ها ناقص یا اشتباه","نامشخص"];
function update(){
  let c=0; document.querySelectorAll('.q').forEach(q=>{
    if(q.querySelector('input[type=radio]:checked')) c++; });
  document.getElementById('count').textContent=c;
}
document.addEventListener('change',update);
function esc(s){return '"'+String(s).replace(/"/g,'""')+'"';}
function exportCsv(){
  const rows=[["id","verdict","comment"]];
  document.querySelectorAll('.q').forEach(q=>{
    const r=q.querySelector('input[type=radio]:checked');
    const t=q.querySelector('textarea');
    rows.push([q.dataset.id, r?r.value:"", t.value]);
  });
  const csv="\\ufeff"+rows.map(r=>r.map(esc).join(",")).join("\\n");
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
  a.download='review_results.csv'; a.click();
}
</script></body></html>
"""


def build_card(q, imgs, pdf_found, idx):
    opts = [q["option_1"], q["option_2"], q["option_3"], q["option_4"]]
    radios = ["correct", "bad_text", "bad_question", "bad_options", "unsure"]
    labels = ["درست", "متن خراب", "سؤال ناقص یا ترکیبی", "گزینه‌ها ناقص یا اشتباه", "نامشخص"]
    rid = f"q{q['id']}"
    rad = "".join(
        f'<label><input type="radio" name="{rid}" value="{v}"> {html.escape(l)}</label>'
        for v, l in zip(radios, labels))
    if imgs:
        img_html = "".join(
            f'<div>صفحه {pg}</div><img src="pages/{html.escape(p.name)}">' for pg, p in imgs)
    elif pdf_found:
        img_html = '<div class="noimg">صفحه‌ی این سؤال در PDF پیدا نشد (شماره‌ی صفحه یا --page-base را بررسی کنید).</div>'
    else:
        img_html = f'<div class="noimg">PDF این کتاب در پوشه‌ی --pdf-root پیدا نشد: {html.escape(q["book_title"])}</div>'
    flag = q["review_reason"] or "-"
    text = (
        f"شماره: {q['number']}\n\n{q['stem']}\n\n"
        f"۱) {opts[0]}\n۲) {opts[1]}\n۳) {opts[2]}\n۴) {opts[3]}")
    return f"""<div class="q" data-id="{q['id']}">
<div class="meta">[{idx}] کتاب: {html.escape(q['book_title'])} | سؤال {q['number']} | صفحه‌ها {q['start_page']}–{q['end_page']} | پرچم: {html.escape(flag)} | id={q['id']}</div>
<div class="pages">{img_html}</div>
<div class="meta">متن استخراج‌شده:</div>
<div class="text">{html.escape(text)}</div>
<div class="verdict">{rad}</div>
<textarea placeholder="توضیح (اختیاری)"></textarea>
</div>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True, help="مسیر konkur_questions.db")
    ap.add_argument("--pdf-root", default="", help="پوشه‌ای که PDFهای کتاب‌ها داخلش است (جستجوی بازگشتی)")
    ap.add_argument("--out", default="review", help="پوشه‌ی خروجی")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--zoom", type=float, default=1.6)
    ap.add_argument("--page-base", type=int, default=1, help="شماره‌ی PDF متناظر با صفحه‌ی ۱ در DB")
    args = ap.parse_args()

    out = Path(args.out)
    (out / "pages").mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    sample = draw_sample(con, args.n, args.seed)
    con.row_factory = sqlite3.Row
    books = {r["book_id"]: dict(r) for r in con.execute("SELECT * FROM books")}
    index = pdf_index(args.pdf_root)

    cards = []
    rows_for_json = []
    for idx, q in enumerate(sample, 1):
        book = books.get(q["book_id"], {})
        q["book_title"] = book.get("title", "")
        name = nfc(re.split(r"[\\/]", str(book.get("rel_path", "")))[-1]).lower()
        pdf = index.get(name)
        imgs = []
        if pdf:
            pages = list(range(q["start_page"], q["end_page"] + 1))[:3]
            imgs = render_pages(pdf, pages, out / "pages", q["book_id"], args.zoom, args.page_base)
        cards.append(build_card(q, imgs, pdf is not None, idx))
        rows_for_json.append({"id": q["id"], "book_title": q["book_title"], "number": q["number"],
                              "start_page": q["start_page"], "end_page": q["end_page"],
                              "needs_review": q["needs_review"], "review_reason": q["review_reason"],
                              "stem": q["stem"], "option_1": q["option_1"], "option_2": q["option_2"],
                              "option_3": q["option_3"], "option_4": q["option_4"]})

    with open(out / "sample.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_for_json[0].keys()))
        w.writeheader()
        w.writerows(rows_for_json)
    (out / "sample.json").write_text(json.dumps(rows_for_json, ensure_ascii=False, indent=1), encoding="utf-8")

    page = HTML_HEAD.replace("__N__", str(len(sample))) + "\n".join(cards) + HTML_TAIL
    (out / "review.html").write_text(page, encoding="utf-8")
    with_pdf = sum(1 for c in cards if "PDF این کتاب" not in c)
    print(f"نمونه: {len(sample)} سؤال | کارت‌های دارای PDF: {with_pdf}")
    print(f"خروجی: {out / 'review.html'}")


if __name__ == "__main__":
    main()
