"""Preview and apply a scoped metadata change through the collection transaction lock."""
from contextlib import ExitStack
from hashlib import sha256

from .article_changes import install_article_files
from .catalog import group_values
from .history import snapshot
from .importing import digest, tree_fingerprint
from .renumber import id_operation
from .repository import LIST_FIELDS, article_source, parse_article, record_article_edit, validate_review_deadline

FIELDS = {"owner": "Owner", "categories": "Categories", "products": "Products",
          "tags": "Tags", "review_on": "Next review date", "regions": "Regions", "countries": "Countries"}
MODES = {"replace": "Replace", "add": "Add", "remove": "Remove", "clear": "Clear"}
MAX_SELECTION = 40
STALE_BULK = "The saved articles or collection settings changed after this preview. No changes were applied. Generate a new preview."


class BulkConflict(ValueError):
    pass


def supports(field, mode):
    return mode == "replace" or (mode == "clear" and field != "owner") or (field in LIST_FIELDS and mode in ("add", "remove"))


def fields(repo):
    return {**FIELDS, **{name: definition.get("label", name) for name, definition in repo.custom_fields.items()}}


def selection(repo, raw):
    keys = list(dict.fromkeys(filter(None, raw.split(","))))
    if not 1 <= len(keys) <= MAX_SELECTION:
        raise ValueError(f"Select between 1 and {MAX_SELECTION} language editions in the catalog.")
    paths = []
    for key in keys:
        article_id, _, language = key.partition("/")
        path = repo.article_path(article_id, language)
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"The selected edition {key} is unavailable. Return to the catalog and select it again.")
        paths.append(path)
    return paths


def typed_value(repo, field, text):
    if isinstance(text, list):
        if field not in LIST_FIELDS or not all(isinstance(item, str) for item in text):
            raise ValueError("Invalid list of metadata values.")
        return list(group_values({field: text}, field, repo.category_aliases))
    value = text.strip()
    if field == "owner" and (not value or "\n" in value or "\r" in value):
        raise ValueError("Enter an owner on one line.")
    if field in LIST_FIELDS:
        proposals = [part.strip() for line in value.splitlines() for part in line.split(",") if part.strip()]
        return list(group_values({field: proposals}, field, repo.category_aliases))
    if not value:
        return None
    kind = repo.custom_fields.get(field, {}).get("type")
    if kind == "integer":
        try:
            return int(value)
        except ValueError:
            raise ValueError("Enter a whole number for this field.") from None
    if kind == "boolean":
        if value.casefold() not in ("true", "false"):
            raise ValueError("Enter true or false for this field.")
        return value.casefold() == "true"
    if "\n" in value or "\r" in value:
        raise ValueError("Enter this value on one line.")
    return value


def build_plan(repo, raw, field, mode, text):
    if field not in fields(repo) or mode not in MODES or not supports(field, mode):
        raise ValueError("Choose a supported field and operation. Add and Remove apply only to lists.")
    proposed = None if mode == "clear" else typed_value(repo, field, text)
    if mode in ("add", "remove") and not proposed:
        raise ValueError("Enter one or more values to add or remove.")
    paths = selection(repo, raw)
    trees = {article_id: tree_fingerprint(repo.path("articles", article_id))
             for article_id in {path.parent.name for path in paths}}
    changes = {}
    rows = []
    for path in paths:
        original, body = parse_article(path.read_text(encoding="utf-8"))
        old = original.get(field)
        new = proposed
        if field == "review_on":
            validate_review_deadline(new, previous=old)
        if field in LIST_FIELDS and mode in ("add", "remove"):
            if field in original and (not isinstance(old, list) or not all(isinstance(x, str) for x in old)):
                raise ValueError(f"Correct the invalid {fields(repo)[field]} on {path.parent.name} before editing it in bulk.")
            existing = old or []

            def canonical(item):
                labels = group_values({field: [item]}, field, repo.category_aliases)
                return labels[0].casefold() if labels else item.casefold()

            if mode == "add":
                present = {canonical(item) for item in existing}
                new = [*existing, *(item for item in proposed if canonical(item) not in present)]
            else:
                removals = {canonical(item) for item in proposed}
                new = [item for item in existing if canonical(item) not in removals]
        if field in LIST_FIELDS and not new and field not in original:
            new = None
        metadata = original.copy()
        if new is None:
            metadata.pop(field, None)
        else:
            metadata[field] = new
        if metadata != original:
            record_article_edit(metadata, body)
            changes[path] = metadata, body
        rows.append((path, original.get("title", path.parent.name), old, new, path in changes))
    config = sha256(repo.path("kbforge.yaml").read_bytes()).hexdigest()
    return digest([raw, field, mode, proposed, config, trees]), rows, changes, trees


def apply_bulk(repo, raw, field, mode, text, expected):
    with id_operation(repo):
        try:
            signature, _, changes, trees = build_plan(repo, raw, field, mode, text)
        except FileNotFoundError:
            raise BulkConflict(STALE_BULK) from None
        if signature != expected:
            raise BulkConflict(STALE_BULK)
        if not changes:
            return 0
        affected = sorted({path.parent.name for path in changes})
        with ExitStack() as recovery:
            for article_id in affected:
                recovery.enter_context(snapshot(repo, article_id, f"Before bulk edit: {fields(repo)[field]}",
                                                expected=trees[article_id], kind="bulk"))
            if build_plan(repo, raw, field, mode, text)[0] != expected:
                raise BulkConflict(STALE_BULK)
            updates = {path: article_source(metadata, body, raw_body=True).encode("utf-8")
                       for path, (metadata, body) in changes.items()}
            install_article_files(repo, updates)
        return len(changes)
