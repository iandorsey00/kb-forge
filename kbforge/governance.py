"""Collection health and review records."""
from datetime import date
from hashlib import sha256

from .history import snapshot
from .renumber import id_operation
from .repository import parse_article, save_article, validate_review_deadline

REVIEWS = {
    "missing": "Missing next review date",
    "overdue": "Overdue reviews",
    "due30": "Due within 30 days",
    "due60": "Due within 60 days",
    "due90": "Due within 90 days",
    "translations": "Outdated translations",
    "required": "Missing required metadata",
}
OUTCOMES = {"unchanged": "No content changes needed", "updated": "Content changes made",
            "follow-up": "Content changes still needed"}


def review_flags(metadata, source, today):
    if metadata.get("status") == "retired":
        return set()
    flags = set()
    if any(metadata.get(key) is None or not str(metadata[key]).strip()
           for key in ("id", "title", "owner", "type", "language", "status", "revision", "updated_on")):
        flags.add("required")
    value = metadata.get("review_on")
    if not value:
        flags.add("missing")
    else:
        try:
            days = (date.fromisoformat(value) - today).days
        except (TypeError, ValueError):
            pass  # The collection validator reports malformed dates.
        else:
            if days < 0:
                flags.add("overdue")
            else:
                flags.update(f"due{limit}" for limit in (30, 60, 90) if days <= limit)
    if metadata.get("translation_of") and source:
        current, used = source.get("revision"), metadata.get("source_revision")
        if type(current) is int and type(used) is int and 0 < used < current:
            flags.add("translations")
    return flags


def assess(rows, *, today=None):
    today = today or date.today()
    sources = {(path.parent.name, path.stem): meta for path, meta, _, error in rows if not error}
    return {
        path: review_flags(meta, sources.get((path.parent.name, str(meta.get("translation_of")))), today)
        for path, meta, _, error in rows if not error
    }


def record_review(repo, path, *, signature, next_date, outcome, attribution="", completed="", today=None):
    today = today or date.today()
    validate_review_deadline(next_date, today=today)
    try:
        reviewed = date.fromisoformat(completed) if completed else today
    except ValueError:
        raise ValueError("Supply a valid completed review date.") from None
    if not next_date or outcome not in OUTCOMES:
        raise ValueError("Choose a review outcome and a next review date on or after today.")
    if reviewed > today:
        raise ValueError("The completed review cannot be in the future.")
    with id_operation(repo):
        saved = path.read_bytes()
        if sha256(saved).hexdigest() != signature:
            raise ValueError("The saved article changed after this review form opened. No changes were applied. Reopen the review form.")
        meta, body = parse_article(saved.decode("utf-8"))
        if meta.get("status") == "retired":
            raise ValueError("Only active editions can be marked as reviewed.")
        event = {"at": reviewed.isoformat(), "outcome": outcome}
        if attribution:
            event["by"] = attribution
        if meta.get("_kbforge_last_review") == event and meta.get("review_on") == next_date:
            return False
        with snapshot(repo, path.parent.name, f"Review recorded: {OUTCOMES[outcome]}", attribution=attribution, kind="review"):
            save_article(path, {**meta, "_kbforge_last_review": event, "review_on": next_date}, body, raw_body=True)
        return True
