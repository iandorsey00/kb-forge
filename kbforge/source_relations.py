"""Advisory version comparisons and private source relationships."""

from difflib import SequenceMatcher
from pathlib import Path
import re

from .repository import load_article
from .source_profiles import normalized_label

REVISION = re.compile(r"(?i)(?:[\s_.-]+)(?:r|rev(?:ision)?|v)[\s_.-]*[0-9]+(?:\.[0-9]+)*$")
DECISIONS = {"related": "Retain as related versions", "prefer-current": "Prefer this original",
             "prefer-other": "Prefer the other original", "defer": "Defer review"}


def comparable_name(name):
    return REVISION.sub("", normalized_label(Path(name).stem)).replace("_", " ").replace("-", " ")


def candidates(repo, db, source):
    source_name = comparable_name(source["name"])
    title = normalized_label(source["title"])
    known = {}
    for left, right, decision, preferred in db.execute(
        "SELECT * FROM source_relations WHERE first_id=? OR second_id=?", (source["id"], source["id"])
    ):
        known[right if left == source["id"] else left] = decision, preferred
    found = []
    for row in db.execute("""SELECT r.id, r.name, r.title, r.extension FROM records r
                             LEFT JOIN source_assignments a ON r.id=a.record_id
                             WHERE r.active=1 AND r.id!=? AND coalesce(a.excluded,0)=0""", (source["id"],)):
        name, other_title = comparable_name(row["name"]), normalized_label(row["title"])
        exact = bool(source_name and source_name == name)
        similar = bool(title and other_title and min(len(title), len(other_title)) >= 8
                       and SequenceMatcher(None, title[:200], other_title[:200], autojunk=False).ratio() >= .87)
        if not exact and not similar and row["id"] not in known:
            continue
        evidence = []
        if exact:
            evidence.append("Matching filename stem across formats" if row["extension"] != source["extension"]
                            else "Matching filename stem or revision suffix")
        if similar:
            evidence.append("Similar title")
        decision, preferred = known.get(row["id"], ("", None))
        if decision:
            evidence.append("Preferred source #" + str(preferred) if preferred else DECISIONS[decision])
        locations = list(db.execute("SELECT original_path FROM locations WHERE active=1 AND record_id=? ORDER BY id LIMIT 2",
                                    (row["id"],)))
        dates = set()
        reviewed = db.execute("""SELECT e.revision_date FROM source_editorial e JOIN records r ON e.record_id=r.id
                                 WHERE r.id=? AND r.fingerprint=e.date_fingerprint""", (row["id"],)).fetchone()
        if reviewed and reviewed[0]:
            dates.add(reviewed[0])
        for key, language in db.execute("SELECT article_id, language FROM article_links WHERE record_id=?", (row["id"],)):
            try:
                details, _ = load_article(repo.article_path(key, language))
                if value := details.get("source_revision_date"):
                    dates.add(str(value))
            except (OSError, ValueError):
                continue
        found.append((row, evidence, locations, sorted(dates)))
    return found[:30]


def review(catalog, db, record, candidate, decision):
    if decision not in DECISIONS or candidate == record:
        raise ValueError("Choose a different source and a review decision.")
    catalog.record(db, candidate)
    first, second = sorted((record, candidate))
    preferred = record if decision == "prefer-current" else candidate if decision == "prefer-other" else None
    saved = "related" if preferred is not None else decision
    with db:
        db.execute("""INSERT INTO source_relations VALUES (?,?,?,?)
                      ON CONFLICT(first_id,second_id) DO UPDATE SET
                        decision=excluded.decision, preferred_id=excluded.preferred_id""",
                   (first, second, saved, preferred))
