"""Private evidence and eligibility decisions bound to a source version."""

import re

from .presentation import valid_source_date

ELIGIBILITY = {"unreviewed": "Unreviewed", "current": "Current approved reference",
               "superseded": "Superseded reference", "restricted": "Ineligible"}
DATE_LINE = re.compile(
    r"^\s*(?:source revision date|revision date|release date|发布日期|修订日期)\s*[:：]\s*(.*?)\s*$",
    re.IGNORECASE,
)
BYLINE = re.compile(r"^\s*(?:written by|by|author|作者)\s*[:：]?\s+(.+?)\s+[|·—–-]\s+(.+?)\s*$", re.IGNORECASE)
CREDIT = re.compile(r"^\s*(?:credited author|author|作者)\s*[:：]\s*(.{1,120}?)\s*$", re.IGNORECASE)
REVISION_COLUMNS = {"revision", "rev", "version", "修订", "版本"}
DATE_COLUMNS = {"date", "revision date", "release date", "日期", "修订日期", "发布日期"}


def credited_source_author(metadata, text):
    author = metadata.get("author")
    if isinstance(author, str) and author.strip():
        return author.strip()
    credits = {match[1] for line in text.splitlines() if not BYLINE.match(line) and (match := CREDIT.match(line))}
    return next(iter(credits)) if len(credits) == 1 else ""


def date_suggestions(text, *, markdown="", author=""):
    dates, ambiguous = set(), False
    for line in text.splitlines():
        match = DATE_LINE.match(line)
        byline = BYLINE.match(line)
        if match or (byline and author and byline[1].casefold() == author.strip().casefold()):
            value, evidence = (match[1], "labeled date") if match else (byline[2], "credited byline")
            if valid_source_date(value):
                dates.add((value, evidence))
            else:
                ambiguous = True
    columns = None
    for number, line in enumerate(markdown.splitlines(), 1):
        cells = [cell.strip().casefold() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 1:
            columns = None
            continue
        date_columns = [index for index, cell in enumerate(cells) if cell in DATE_COLUMNS]
        if date_columns and REVISION_COLUMNS.intersection(cells):
            columns = (len(cells), date_columns[0])
        elif columns and len(cells) == columns[0]:
            value = cells[columns[1]]
            if valid_source_date(value):
                dates.add((value, f"revision table, Markdown line {number}"))
            elif value and not re.fullmatch(r":?-+:?", value):
                ambiguous = True
    return sorted(dates), ambiguous or len({value for value, _ in dates}) > 1


def ai_review_enabled(db):
    row = db.execute("SELECT value FROM source_review_settings WHERE name='ai-review'").fetchone()
    return bool(row and row[0] == "enabled")


def set_ai_policy(db, enabled):
    with db:
        db.execute("INSERT OR REPLACE INTO source_review_settings VALUES ('ai-review', ?)",
                   ("enabled" if enabled else "disabled",))


def editorial_state(db, record):
    row = db.execute("SELECT * FROM source_editorial WHERE record_id=?", (record["id"],)).fetchone()
    if row is None:
        return {"eligibility": "unreviewed", "revision_date": "", "date_evidence": ""}
    item = dict(row)
    if item["eligibility_fingerprint"] != record["fingerprint"]:
        item["eligibility"] = "unreviewed"
    if item["date_fingerprint"] != record["fingerprint"]:
        item["revision_date"] = ""
        item["date_evidence"] = ""
    return item


def date_history(db, record_id):
    return db.execute("""SELECT revision_date, date_evidence, recorded_at FROM source_date_history
                         WHERE record_id=? ORDER BY id DESC LIMIT 20""", (record_id,)).fetchall()


def save_eligibility(db, record, value, expected):
    if not ai_review_enabled(db) or value not in ELIGIBILITY:
        raise ValueError("Enable and review this collection's local eligibility policy first.")
    if record["fingerprint"] != expected:
        raise ValueError("The source changed. Reopen the source before recording eligibility.")
    with db:
        db.execute("""INSERT INTO source_editorial(record_id, eligibility, eligibility_fingerprint)
                      VALUES (?, ?, ?) ON CONFLICT(record_id) DO UPDATE SET
                        eligibility=excluded.eligibility, eligibility_fingerprint=excluded.eligibility_fingerprint""",
                   (record["id"], value, expected))


def save_date(db, record, value, evidence, expected):
    if record["fingerprint"] != expected:
        raise ValueError("The source changed. Reopen it before recording date evidence.")
    if ((value and (not valid_source_date(value) or not evidence)) or
            (evidence and not value) or len(evidence) > 2000):
        raise ValueError("Enter a confirmed YYYY, YYYY-MM or YYYY-MM-DD date and its evidence location, or clear both.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("""SELECT revision_date, date_evidence, date_fingerprint
                                 FROM source_editorial WHERE record_id=?""", (record["id"],)).fetchone()
        if previous is not None and tuple(previous) == (value, evidence, expected):
            return
        if previous is not None and previous["revision_date"]:
            db.execute("""INSERT INTO source_date_history(record_id, revision_date, date_evidence, fingerprint)
                          VALUES (?, ?, ?, ?)""", (record["id"], *previous))
        db.execute("""INSERT INTO source_editorial(record_id, revision_date, date_evidence, date_fingerprint)
                      VALUES (?, ?, ?, ?) ON CONFLICT(record_id) DO UPDATE SET
                        revision_date=excluded.revision_date, date_evidence=excluded.date_evidence,
                        date_fingerprint=excluded.date_fingerprint""",
                   (record["id"], value, evidence, expected))
