"""Portable article snapshots, comparisons, and guarded edition restoration."""

from contextlib import contextmanager
from datetime import datetime, timezone
from difflib import unified_diff
from hashlib import file_digest
from itertools import islice
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

from .article_changes import install_article_files
from .renumber import LINKS, id_operation
from .repository import ARTICLE_ASSET, INITIAL_BODY, TOKEN, article_source, load_article, read_mapping, record_article_edit, write_json

STAMP = re.compile(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}")
SAFE_FIELDS = ("id", "language", "status", "revision", "updated_on", "previous_ids",
               "translation_of", "review_on", "_kbforge_last_review")
STALE = "The article changed after this preview. Review the current article before restoring."


def new_revision_id():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]


def write_manifest(path, article_id, summary, *, attribution="", kind="edit"):
    write_json(path, {
        "version": 1, "article_id": article_id, "at": datetime.now(timezone.utc).isoformat(),
        "summary": summary, "attribution": attribution, "kind": kind,
    })


@contextmanager
def snapshot(repo, article_id, summary, *, attribution="", expected=None, kind="edit"):
    """Call under the collection writer lock. Preserve a verified copy before changing files."""
    from .importing import tree_fingerprint

    source = repo.path("articles", article_id)
    before = tree_fingerprint(source)
    if not before or (expected is not None and before != expected):
        raise ValueError("The saved article changed. Review it before making changes.")
    parent = repo.path("history", "revisions", article_id)
    parent.mkdir(parents=True, exist_ok=True)
    destination = parent / new_revision_id()
    with TemporaryDirectory(dir=parent, prefix=".staging-") as temporary:
        entry = Path(temporary) / "entry"
        shutil.copytree(source, entry / "article")
        if tree_fingerprint(entry / "article") != before or tree_fingerprint(source) != before:
            raise ValueError("The article changed while its recovery copy was being made.")
        write_manifest(entry / "revision.json", article_id, summary, attribution=attribution, kind=kind)
        entry.rename(destination)
    try:
        yield before
    except BaseException:
        # If the live tree differs, retain the recovery copy for manual recovery.
        if tree_fingerprint(source) == before:
            shutil.rmtree(destination)
        raise


def article_archive_ids(repo, article_id):
    if not TOKEN.fullmatch(article_id):
        raise ValueError("Choose a valid article ID.")
    folder = repo.path("articles", article_id)
    if not folder.is_dir():
        folder = repo.path("trash", article_id, "article")
    if not folder.is_dir():
        raise ValueError("Open an active or trashed article to view its history.")
    ids = {article_id}
    for edition in folder.glob("*.md"):
        metadata, _ = load_article(edition)
        previous = metadata.get("previous_ids", [])
        if isinstance(previous, list):
            ids.update(value for value in previous if isinstance(value, str) and TOKEN.fullmatch(value))
    return ids


def history_entries(repo, article_id):
    ids = article_archive_ids(repo, article_id)
    paths = []
    for archive_id in ids:
        for kind in ("revisions", "imports"):
            parent = repo.path("history", kind, archive_id)
            if parent.is_symlink():
                raise ValueError("The history folder is linked. Repair it before viewing revisions.")
            if parent.is_dir():
                paths.extend((entry.name, f"{archive_id}/{kind}/{entry.name}")
                             for entry in parent.iterdir() if STAMP.fullmatch(entry.name))
    entries = [read_entry(repo, article_id, ref, ids=ids) for _, ref in paths]
    return sorted(entries, key=lambda entry: (entry[2].get("at", ""), entry[0]), reverse=True)


def read_entry(repo, article_id, ref, *, ids=None):
    archive_id, _, rest = ref.partition("/")
    kind, _, stamp = rest.partition("/")
    if archive_id not in (ids or article_archive_ids(repo, article_id)) or kind not in ("revisions", "imports") or not STAMP.fullmatch(stamp):
        raise ValueError("Select a revision belonging to this article.")
    path = repo.path("history", kind, archive_id, stamp)
    folder = path / "article" if kind == "revisions" else path
    manifest = path / ("revision.json" if kind == "revisions" else ".revision.json")
    if path.is_symlink() or folder.is_symlink() or manifest.is_symlink() or not folder.is_dir():
        raise ValueError("The recovery snapshot is unavailable or linked.")
    metadata = read_mapping(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {
        "summary": "Before package update",
        "at": datetime.strptime(stamp.partition("-")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat(),
        "attribution": "",
    }
    return ref, folder, metadata


def asset_changes(old, current):
    def fingerprints(folder):
        values = {}
        for path in (folder / "assets").glob("*"):
            if path.is_file() and not path.is_symlink() and ARTICLE_ASSET.fullmatch(path.name):
                with path.open("rb") as stream:
                    values[path.name] = file_digest(stream, "sha256").hexdigest()
        return values
    before, after = fingerprints(old), fingerprints(current)
    return [(name, "Added" if name not in before else "Removed" if name not in after else "Changed")
            for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)]


def compare(repo, article_id, language, ref):
    _, folder, record = read_entry(repo, article_id, ref)
    current = repo.article_path(article_id, language)
    previous = folder / current.name
    if previous.is_symlink() or current.is_symlink() or not previous.is_file():
        raise ValueError("This snapshot has no saved copy of that edition.")
    old, old_body = load_article(previous)
    live, live_body = load_article(current) if current.is_file() else ({}, "")
    fields = [(key, old.get(key), live.get(key)) for key in sorted(old.keys() | live.keys()) if old.get(key) != live.get(key)]
    patch = unified_diff(old_body.splitlines()[:1000], live_body.splitlines()[:1000],
                         fromfile="Snapshot", tofile="Current", lineterm="")
    markdown = "\n".join(islice(patch, 301))
    return record, fields, markdown, asset_changes(folder, current.parent), old


def restore_signature(repo, article_id, language, ref):
    from .importing import digest, tree_fingerprint
    _, folder, _ = read_entry(repo, article_id, ref)
    current = repo.article_path(article_id, language)
    old = folder / current.name
    if not current.is_file() or current.is_symlink() or not old.is_file() or old.is_symlink():
        raise ValueError("Restore a saved edition of an active article.")
    return digest([article_id, language, ref, tree_fingerprint(current.parent), tree_fingerprint(folder)])


def restore(repo, article_id, language, ref, expected):
    from .importing import asset_bytes, image_refs, tree_fingerprint
    with id_operation(repo):
        if restore_signature(repo, article_id, language, ref) != expected:
            raise ValueError(STALE)
        path = repo.article_path(article_id, language)
        _, folder, _ = read_entry(repo, article_id, ref)
        historical, body = load_article(folder / path.name)
        current, current_body = load_article(path)
        if current.get("translation_of") != historical.get("translation_of"):
            raise ValueError("The historical and current editions have different translation relationships.")
        metadata = {key: value for key, value in historical.items() if key not in (*SAFE_FIELDS, INITIAL_BODY)}
        metadata.update({key: current[key] for key in SAFE_FIELDS if key in current})
        if current.get("translation_of"):
            metadata["source_revision"] = historical["source_revision"]
            source, _ = load_article(repo.article_path(article_id, current["translation_of"]))
            if type(metadata["source_revision"]) is not int or not 1 <= metadata["source_revision"] <= source["revision"]:
                raise ValueError("The historical translation points to an unavailable source revision.")
        # References saved before a renumbering should follow the retained IDs.
        aliases = {}
        for other_path, other, _, error in repo.scan():
            previous = other.get("previous_ids", [])
            if not error and isinstance(previous, list):
                for old_id in previous:
                    if isinstance(old_id, str):
                        aliases.setdefault(old_id, set()).add(other_path.parent.name)
        renamed = {old: next(iter(targets)) for old, targets in aliases.items() if len(targets) == 1}
        if renamed:
            def rewrite_link(match):
                target = renamed.get(match["id"])
                return match["destination"] + "../" + target if target else match[0]

            body = LINKS.sub(rewrite_link, body)
            related = metadata.get("related")
            if isinstance(related, list):
                metadata["related"] = [renamed.get(item, item) if isinstance(item, str) else item for item in related]
        before = tree_fingerprint(path.parent)
        changed_assets = {}
        for name in image_refs(body):
            old = folder / "assets" / name
            if not ARTICLE_ASSET.fullmatch(name) or old.is_symlink() or not old.is_file():
                continue
            asset = path.parent / "assets" / name
            with old.open("rb") as stream:
                data = asset_bytes(name, stream.read(8 * 1024 * 1024 + 1))
            if not asset.is_file() or asset.stat().st_size != len(data) or asset.read_bytes() != data:
                changed_assets[name] = data
        for other in path.parent.glob("*.md"):
            if other != path and changed_assets and set(changed_assets).intersection(image_refs(load_article(other)[1])):
                raise ValueError("Some historical images are shared by another edition. Restore the image under a new name manually.")
        metadata_without_marker = {key: value for key, value in current.items() if key != INITIAL_BODY}
        if metadata == metadata_without_marker and body == current_body and not changed_assets:
            return False
        # A restore is always a new substantive revision.
        metadata.pop(INITIAL_BODY, None)
        record_article_edit(metadata, current_body)
        updates = {path.parent / "assets" / name: data for name, data in changed_assets.items()}
        updates[path] = article_source(metadata, body, raw_body=True).encode("utf-8")
        with snapshot(repo, article_id, f"Before restoring {language} from {ref}", expected=before, kind="restore"):
            install_article_files(repo, updates)
    return True
