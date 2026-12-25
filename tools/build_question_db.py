#!/usr/bin/env python3
"""
Build a question bank SQLite database from an OCR'd PDF archive.

Input : a SQLite archive with tables books(book_id, rel_path, title, total_pages, status)
        and pages(book_id, page_num, is_scan, method, lines_json, assets_json, text).
Output: a new SQLite database with:
        - books      : one row per source book
        - questions  : one row per detected multiple-choice question
        - questions_fts : FTS5 full-text index over stem / options / tags

Heuristics are documented in README-style comments below and in the
generated `meta` table so the database is self-describing.

Usage:
    python3 build_question_db.py SOURCE.db OUTPUT.db
"""
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict

BUILDER_VERSION = "1.0.0"

# Persian/Arabic digits -> ASCII
PD = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

# Lines with these roles are page furniture, not question content.
SKIP_ROLES = {"header", "pagenum", "footnote"}
# largest forward jump in question numbers accepted as a new question (absorbs OCR misses)
MAX_JUMP = 25
# questions longer than this many text lines are flagged for review
MAX_LINES = 80
# only blocks with all four option labels are stored as questions (the rest are mostly theory text)
MIN_OPTIONS = 4
# figure_text is labels inside diagrams; kept separately, not in the stem.
FIGURE_ROLES = {"figure_text"}

# A question starts at a line like: "۱۲۴- ...", "@ ۲۶. ...", "آ) ۱۲۸- ...", "..۱-. ..."
# Options use ")" so they never match here.
Q_START = re.compile(
    r"^\s*(?:[آ-ی]\)\s*)?[@~\[\*\.\s]*([۰-۹0-9]{1,4})\s*[-ـ–]\s*(?=\S)"
)
# A line starting with one of these begins the answer/explanation part: close the current question.
CLOSE_RE = re.compile(r"^\s*(?:پاسخ|گزینه|گزینهٔ|تشریح|نکته|پاسخنامه)")
OPT_MARK = re.compile(r"(?:^|(?<=\s))([۱۲۳۴1234])\s*\)\s*")

YEAR = r"(?:۱۳[۰-۹]{2}|۱۴[۰-۹]{2}|13[0-9]{2}|14[0-9]{2})"
TAG_RE = re.compile(r"(?:سراسری|کنکور|خارج|آزمون)[^\n()]{0,25}?(" + YEAR + r")")
SECTION_RE = re.compile(r"آزمون\s*[۰-۹0-9]+\s*[:：]?\s*[^\n]{0,20}?(" + YEAR + r")")
SESSIONS = ["نوبت اول", "نوبت دوم", "خرداد", "تیر", "دی", "بهمن", "اسفند", "ویژه"]

SUBJECT_KEYWORDS = {
    "زیست‌شناسی": ["یاخته", "دنا", "پروتئین", "ژن", "نوکلئوتید", "آنزیم", "فتوسنتز",
                    "گیاه", "جانور", "ژنتیک", "هورمون", "کلیه", "نورون", "باکتری", "همانندسازی"],
    "شیمی": ["مول", "واکنش", "اتم", "عنصر", "محلول", "اسید", "باز", "الکترون",
             "یون", "کربن", "گاز", "ph", "هیدروکربن"],
    "فیزیک": ["نیرو", "شتاب", "سرعت", "جرم", "انرژی", "ولتاژ", "جریان", "مقاومت",
              "موج", "فشار", "دما", "میدان", "نیوتن", "کار", "گرانش"],
    "ریاضی": ["تابع", "معادله", "مشتق", "انتگرال", "حد", "ماتریس", "مثلث", "دایره",
              "مجموعه", "احتمال", "لگاریتم", "بردار", "دنباله", "نامساوی", "مثلثات"],
}


def norm(s: str) -> str:
    return s.replace("ي", "ی").replace("ك", "ک").replace("\u0640", "")


def to_int(s: str):
    try:
        return int(s.translate(PD))
    except ValueError:
        return None


def boxes_overlap_y(a, b):
    return not (a[3] < b[1] or b[3] < a[1])


class Question:
    __slots__ = ("book_id", "number", "start_page", "end_page", "lines", "segments")

    def __init__(self, book_id, number, page):
        self.book_id = book_id
        self.number = number
        self.start_page = page
        self.end_page = page
        self.lines = []      # list of text lines (joined later)
        self.segments = []   # list of (page, [box...]) for formula/table overlap


def parse_book(book_id, pages):
    """pages: iterable of (page_num, lines, assets, page_is_scan) ordered by page."""
    questions = []
    current = None
    last_no = 0
    section = (None, None)  # (section_tag, section_year)
    qsection = {}           # id(Question) -> section
    for page_num, lines, assets, _scan in pages:
        asset_boxes = [(a.get("label"), a.get("box")) for a in assets if a.get("box")]
        page_segment_for = None
        for ln in lines:
            role = ln.get("role")
            text = norm(ln.get("text") or "").strip()
            if not text or role in SKIP_ROLES:
                continue
            if role in FIGURE_ROLES:
                continue
            # section header like "آزمون ۳: خرداد ۱۴۰۳"
            m_sec = SECTION_RE.search(text)
            if m_sec and len(text) < 90:
                section = (m_sec.group(0).strip(), to_int(m_sec.group(1)))
            if CLOSE_RE.match(text):
                current = None
                continue
            m = Q_START.match(text)
            n = to_int(m.group(1)) if m else None
            is_start = False
            if n is not None:
                if last_no < n <= last_no + MAX_JUMP:
                    is_start = True
                elif n == 1 and last_no >= 3:
                    is_start = True  # numbering restarts (new section / mock exam)
            if is_start:
                current = Question(book_id, n, page_num)
                questions.append(current)
                last_no = n
                qsection[id(current)] = section
                # keep only the text after the question number
                text = text[m.end():].strip()
            if current is None:
                continue
            if current.end_page != page_num:
                current.end_page = page_num
            current.lines.append(text)
            if page_segment_for is None or page_segment_for[0] != page_num:
                page_segment_for = (page_num, [])
                current.segments.append(page_segment_for)
            page_segment_for[1].append(ln.get("box"))
        # attach asset boxes per segment after lines assigned
    # attach assets to the matching segments
    return questions, qsection


def split_options(full_text: str):
    """Return (stem, [opt1, opt2, opt3, opt4]) when all four labels 1)..4) are present.

    OCR often emits options out of reading order (e.g. 1, 4, 2, 3), so each label is
    located independently and the options are cut at the next label by position.
    """
    found = {}
    for m in OPT_MARK.finditer(full_text):
        k = m.group(1).translate(PD)
        if k not in found:
            found[k] = m
    if len(found) < 4:
        return full_text.strip(), []
    ordered = sorted(found.values(), key=lambda m: m.start())
    stem = full_text[: ordered[0].start()].strip()
    opts = {}
    for i, m in enumerate(ordered):
        end = ordered[i + 1].start() if i + 1 < len(ordered) else len(full_text)
        opts[m.group(1).translate(PD)] = full_text[m.end():end].strip()
    return stem, [opts["1"], opts["2"], opts["3"], opts["4"]]


def detect_tag(text: str):
    m = TAG_RE.search(text)
    if not m:
        return None, None, None, None
    raw = m.group(0).strip()
    year = to_int(m.group(1))
    if year and not (1380 <= year <= 1410):
        year = None
    session = next((s for s in SESSIONS if s in raw), None)
    if "سراسری" in raw:
        kind = "سراسری"
    elif "کنکور" in raw:
        kind = "کنکور"
    elif "خارج" in raw:
        kind = "خارج از کشور"
    elif "آزمون" in raw:
        kind = "آزمون"
    else:
        kind = None
    return raw, year, session, kind


def guess_subject(text: str):
    low = text.lower()
    scores = {}
    for subj, words in SUBJECT_KEYWORDS.items():
        scores[subj] = sum(low.count(w) for w in words)
    best = max(scores.items(), key=lambda kv: kv[1])
    if best[1] < 2:
        return None
    return best[0]


def latin_ratio(text: str) -> float:
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 0.0
    latin = sum(1 for ch in letters if ch.isascii())
    return latin / len(letters)


def build(src_path: str, out_path: str):
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    books = src.execute("SELECT book_id, rel_path, title, total_pages, status FROM books").fetchall()

    out = sqlite3.connect(out_path)
    out.executescript(
        """
        DROP TABLE IF EXISTS meta;
        DROP TABLE IF EXISTS questions_fts;
        DROP TABLE IF EXISTS questions;
        DROP TABLE IF EXISTS books;
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE books (
            book_id TEXT PRIMARY KEY,
            rel_path TEXT NOT NULL,
            title TEXT NOT NULL,
            total_pages INTEGER,
            question_count INTEGER
        );
        CREATE TABLE questions (
            id INTEGER PRIMARY KEY,
            book_id TEXT NOT NULL REFERENCES books(book_id),
            book_title TEXT NOT NULL,
            number INTEGER NOT NULL,
            start_page INTEGER NOT NULL,
            end_page INTEGER NOT NULL,
            stem TEXT NOT NULL,
            option_1 TEXT, option_2 TEXT, option_3 TEXT, option_4 TEXT,
            option_count INTEGER NOT NULL,
            exam_tag TEXT,
            exam_year INTEGER,
            exam_session TEXT,
            exam_kind TEXT,
            section_tag TEXT,
            section_year INTEGER,
            subject_guess TEXT,
            has_formula INTEGER NOT NULL,
            has_table INTEGER NOT NULL,
            latin_ratio REAL NOT NULL,
            needs_review INTEGER NOT NULL,
            review_reason TEXT
        );
        CREATE INDEX idx_q_book ON questions(book_id);
        CREATE INDEX idx_q_year ON questions(exam_year);
        CREATE INDEX idx_q_subject ON questions(subject_guess);
        CREATE VIRTUAL TABLE questions_fts USING fts5(
            stem, options, exam_tag, book_title, tokenize='unicode61'
        );
        """
    )

    total_q = 0
    stats = Counter()
    for book_id, rel_path, title, total_pages, status in books:
        pages_rows = src.execute(
            "SELECT page_num, lines_json, assets_json, is_scan FROM pages WHERE book_id=? ORDER BY page_num",
            (book_id,),
        ).fetchall()
        pages = [
            (pn, json.loads(lj), json.loads(aj), scan)
            for pn, lj, aj, scan in pages_rows
        ]
        # reconstruct per-page assets for overlap checks
        page_assets = {pn: aj for pn, _, aj, _ in pages}  # already parsed lists
        questions, qsection = parse_book(book_id, pages)

        n_book = 0
        for q in questions:
            raw = "\n".join(l for l in q.lines if l)
            raw = norm(raw)
            stem, opts = split_options(raw)
            opts = (opts + [None] * 4)[:4] if opts else [None] * 4
            option_count = sum(1 for o in opts if o)
            if option_count < MIN_OPTIONS:
                stats["rejected_without_4_options"] += 1
                continue

            # formula / table overlap using asset boxes on the segment pages
            has_formula = 0
            has_table = 0
            for page_no, boxes in q.segments:
                if not boxes:
                    continue
                ys = [b for b in boxes if b]
                if not ys:
                    continue
                y0 = min(b[1] for b in ys)
                y1 = max(b[3] for b in ys)
                for a in page_assets.get(page_no, []):
                    box = a.get("box")
                    if not box:
                        continue
                    if boxes_overlap_y((box[0], box[1], box[2], box[3]), (0, y0, 0, y1)):
                        if a.get("label") == "formula":
                            has_formula = 1
                        elif a.get("label") == "table":
                            has_table = 1
            tag_raw, exam_year, session, kind = detect_tag(raw)
            sec_tag, sec_year = qsection.get(id(q), (None, None))
            subject = guess_subject(raw)
            lr = latin_ratio(raw)

            reasons = []
            if len(stem) < 20:
                reasons.append("short_stem")
            if lr > 0.25:
                reasons.append("latin_heavy")
            if len(q.lines) > MAX_LINES:
                reasons.append("too_long")
            needs_review = 1 if reasons else 0

            opt_text = " | ".join(o for o in opts if o)
            cur = out.execute(
                """INSERT INTO questions (book_id, book_title, number, start_page, end_page, stem,
                   option_1, option_2, option_3, option_4, option_count,
                   exam_tag, exam_year, exam_session, exam_kind, section_tag, section_year,
                   subject_guess, has_formula, has_table, latin_ratio, needs_review, review_reason)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    book_id, title, q.number, q.start_page, q.end_page, stem,
                    opts[0], opts[1], opts[2], opts[3], option_count,
                    tag_raw, exam_year, session, kind, sec_tag, sec_year,
                    subject, has_formula, has_table, round(lr, 4), needs_review,
                    ",".join(reasons) or None,
                ),
            )
            out.execute(
                "INSERT INTO questions_fts(rowid, stem, options, exam_tag, book_title) VALUES (?,?,?,?,?)",
                (cur.lastrowid, stem, opt_text, tag_raw or "", title),
            )
            n_book += 1
            stats["questions"] += 1
            stats[f"options_{option_count}"] += 1
            stats["needs_review"] += needs_review
            stats["has_formula"] += has_formula
            stats["has_table"] += has_table
            if exam_year:
                stats["with_year"] += 1
        out.execute(
            "INSERT INTO books (book_id, rel_path, title, total_pages, question_count) VALUES (?,?,?,?,?)",
            (book_id, rel_path, title, total_pages, n_book),
        )
        total_q += n_book

    out.executemany(
        "INSERT INTO meta (key, value) VALUES (?,?)",
        [
            ("builder_version", BUILDER_VERSION),
            ("source_books", str(len(books))),
            ("question_count", str(total_q)),
            ("notes", "Heuristic extraction from OCR. See README in repo for limits."),
        ],
    )
    out.commit()
    out.execute("VACUUM")
    out.close()
    src.close()
    return stats


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    st = build(sys.argv[1], sys.argv[2])
    for k, v in sorted(st.items()):
        print(f"{k}: {v}")
