"""Portable retirement, trash, recovery, and sequential ID correction."""

from contextlib import ExitStack, suppress
from datetime import datetime, timezone
from pathlib import Path
import json
import shutil
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from .importing import digest, tree_fingerprint
from .history import snapshot
from .renumber import apply_changes, id_operation, plan_renumber
from .repository import TOKEN, load_article, markdown_nodes, pandoc, record_article_edit, write_json
from .site_release import active_release, load_release


def article_directory(repo, article_id, trashed=False):
    if not TOKEN.fullmatch(article_id):
        raise ValueError("Choose a valid article ID.")
    return (repo.path("trash", article_id, "article") if trashed
            else repo.path("articles", article_id))


def incoming_references(repo, article_id):
    destination = article_directory(repo, article_id)
    incoming = []
    unreadable = []
    for path, metadata, body, error in repo.scan():
        if path.parent == destination:
            continue
        if error:
            unreadable.append(f"{path.parent.name}/{path.name}")
            continue
        kinds = []
        if isinstance(metadata.get("related"), list) and article_id in metadata["related"]:
            kinds.append("Related article")
        try:
            for node in markdown_nodes(json.loads(pandoc(body, "json"))):
                if node["t"] != "Link":
                    continue
                parts = urlsplit(node["c"][-1][0])
                if not (parts.scheme or parts.netloc) and (path.parent / unquote(parts.path)).resolve().parent == destination:
                    kinds.append("Markdown link")
                    break
        except (ValueError, OSError):
            unreadable.append(f"{path.parent.name}/{path.name}")
        if kinds:
            incoming.append((path.parent.name, path.stem, kinds))
    return incoming, unreadable


def publications_for(repo, article_id):
    found = []
    for name, raw in repo.config.get("publication_destinations", {}).items():
        if not isinstance(raw, str) or not raw:
            continue
        target = (repo.root / Path(raw).expanduser()).resolve()
        try:
            release = active_release(target)
            if release:
                _, manifest = load_release(target, release)
                if any(edition.get("id") == article_id for edition in manifest.get("editions", [])):
                    found.append(name)
        except (ValueError, OSError):
            found.append(f"{name} (could not check)")
    return found


def lifecycle_preview(repo, article_id, action):
    if action not in ("trash", "restore", "delete", "retire", "reassign"):
        raise ValueError("Choose an article management action.")
    trashed = action in ("restore", "delete")
    path = article_directory(repo, article_id, trashed)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("The article is no longer in this location.")
    fingerprint = tree_fingerprint(path)
    editions = [(edition, *load_article(edition)) for edition in sorted(path.glob("*.md"))]
    if not editions:
        raise ValueError("No Markdown editions were found.")
    live = article_directory(repo, article_id)
    entries = repo.reservations()
    other = repo.path("trash", article_id)
    if article_id not in entries:
        raise ValueError("Register the existing article ID before changing its lifecycle.")
    if action == "trash" and other.exists():
        raise ValueError("A trash entry already uses this article ID.")
    if action == "restore" and any(item.name.casefold() == article_id.casefold() for item in live.parent.iterdir()):
        raise ValueError("The active collection already contains this article ID.")
    incoming, unreadable = incoming_references(repo, article_id) if action in ("trash", "reassign") else ([], [])
    releases = publications_for(repo, article_id)
    proposed, changes = "", {}
    if action == "reassign":
        proposed = repo.next_id(entries)
        changes = plan_renumber(repo, article_id, proposed)[-1]
    signature = digest([article_id, action, fingerprint, proposed, incoming, unreadable, releases,
                        sorted((str(file.relative_to(repo.root)), meta, body)
                               for file, (meta, body) in changes.items())])
    return {
        "id": article_id,
        "action": action,
        "editions": [(file.stem, meta.get("title", ""), meta.get("status", "")) for file, meta, _ in editions],
        "assets": sorted(file.relative_to(path).as_posix() for file in (path / "assets").rglob("*") if file.is_file()),
        "incoming": incoming,
        "unreadable": unreadable,
        "publications": releases,
        "new_id": proposed,
        "changes": [file.relative_to(repo.root).as_posix() for file in changes],
        "signature": signature,
    }


def apply_lifecycle(repo, article_id, action, expected):
    with id_operation(repo):
        plan = lifecycle_preview(repo, article_id, action)
        if plan["signature"] != expected:
            raise ValueError("The article or its references changed. Review the action again.")
        active = article_directory(repo, article_id)
        trash = repo.path("trash", article_id)
        entries = repo.reservations()
        registry = repo.path("registry", "ids.yaml")
        if action == "reassign":
            source, destination, registry, entries, edits = plan_renumber(repo, article_id, plan["new_id"])
            with ExitStack() as undo:
                for affected in sorted({file.parent.name for file in edits}):
                    undo.enter_context(snapshot(repo, affected, f"Before reassigning {article_id} to {destination.name}", kind="lifecycle"))
                apply_changes({source: destination}, registry, entries, edits)
            return destination.name
        if action == "retire":
            updates = {}
            for file in sorted(active.glob("*.md")):
                metadata, body = load_article(file)
                if metadata.get("status") != "retired":
                    record_article_edit(metadata, body)
                    metadata["status"] = "retired"
                    updates[file] = metadata, body
            if updates:
                with snapshot(repo, article_id, "Before retiring the article", kind="lifecycle"):
                    apply_changes({}, registry, entries, updates)
        elif action == "trash":
            trash.parent.mkdir(exist_ok=True)
            trash.mkdir()
            try:
                write_json(trash / "trash.json", {
                    "id": article_id, "trashed_at": datetime.now(timezone.utc).isoformat(),
                })
                active.rename(trash / "article")
            except BaseException:
                if active.exists():
                    (trash / "trash.json").unlink(missing_ok=True)
                    trash.rmdir()
                raise
        elif action == "restore":
            (trash / "article").rename(active)
            with suppress(OSError):
                (trash / "trash.json").unlink(missing_ok=True)
                trash.rmdir()
        else:
            # Remove the active trash entry atomically before deleting its files.
            with TemporaryDirectory(dir=trash.parent, prefix=".deleting-") as temporary:
                trash.rename(Path(temporary) / article_id)
    return article_id


def list_trash(repo):
    for path in sorted(repo.path("trash").glob("*")):
        if not TOKEN.fullmatch(path.name) or not path.is_dir() or path.is_symlink():
            continue
        editions = sorted((path / "article").glob("*.md"))
        if editions:
            try:
                metadata, _ = load_article(editions[0])
                title = metadata.get("title") or path.name
            except (OSError, ValueError):
                title = path.name
            yield path.name, title, len(editions)
