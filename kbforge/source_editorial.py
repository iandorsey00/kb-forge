"""Private evidence and eligibility decisions bound to a source version."""

from .presentation import valid_source_date
import re

ELIGIBILITY = {"unreviewed": "Unreviewed", "current": "Current approved reference",
               "superseded": "Superseded reference", "restricted": "Ineligible"}
DATE_LINE = re.compile(
    r"^\s*(?:source revision date|revision date|release date|发布日期|修订日期)\s*[:：]\s*(.*?)\s*$",
    re.IGNORECASE,
)


def date_suggestions(text):
    dates, ambiguous = set(), False
    for number, line in enumerate(text.splitlines(), 1):
        match = DATE_LINE.match(line)
        if not match:
            continue
        if valid_source_date(match[1]):
            dates.add((match[1], number))
        else:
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
    return item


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
        db.execute("""INSERT INTO source_editorial(record_id, revision_date, date_evidence, date_fingerprint)
                      VALUES (?, ?, ?, ?) ON CONFLICT(record_id) DO UPDATE SET
                        revision_date=excluded.revision_date, date_evidence=excluded.date_evidence,
                        date_fingerprint=excluded.date_fingerprint""",
                   (record["id"], value, evidence, expected))
