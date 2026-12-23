"""Install article files with a recoverable, collection-local undo record."""

from hashlib import file_digest, sha256
import os
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

from .repository import ARTICLE_ASSET, TOKEN, read_mapping, write_json

JOURNAL = ".article-recovery"
PROPOSAL_BATCHES = "revision-proposals"
PROPOSAL_ID = re.compile(r"[a-f0-9]{32}")
TRANSFER_ID = re.compile(r"[a-f0-9]{64}\.json")
RECOVERY_REQUIRED = (
    "An interrupted article change requires recovery. Stop all KB Forge instances using this collection, "
    "then run python -m kbforge COLLECTION --recover-article-update."
)


def require_clean(registry):
    if os.path.lexists(registry / JOURNAL):
        raise ValueError(RECOVERY_REQUIRED)


def file_hash(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Article updates require regular files.")
    if path.exists():
        with path.open("rb") as stream:
            return file_digest(stream, "sha256").hexdigest()
    return None


def article_file(repo, relative):
    parts = relative.split("/")
    if len(parts) == 3 and parts[0] == "articles" and parts[2].endswith(".md"):
        path = repo.article_path(parts[1], parts[2][:-3])
    elif (len(parts) == 4 and parts[:1] == ["articles"] and TOKEN.fullmatch(parts[1])
          and parts[2] == "assets" and ARTICLE_ASSET.fullmatch(parts[3])):
        path = repo.path(*parts)
    else:
        raise ValueError("The article recovery record contains an invalid path.")
    if path.parent.resolve() != path.parent:
        raise ValueError("Article updates require an unlinked article and asset folder.")
    return path


def transaction_file(repo, relative):
    parts = relative.split("/")
    if (len(parts) == 4 and parts[:2] == ["registry", PROPOSAL_BATCHES]
            and PROPOSAL_ID.fullmatch(parts[2]) and parts[3] == "batch.json"):
        path = repo.path(*parts)
        if path.parent.resolve() != path.parent:
            raise ValueError("Revision proposals require an unlinked storage folder.")
        return path
    if (parts == ["registry", "ids.yaml"] or
            len(parts) == 3 and parts[:2] == ["registry", "transfer-receipts"] and TRANSFER_ID.fullmatch(parts[2])):
        path = repo.path(*parts)
        if path.parent.resolve() != path.parent:
            raise ValueError("Transfers require unlinked registry folders.")
        return path
    return article_file(repo, relative)


def restore_originals(repo, journal, entries):
    # Verify all preimages and current versions before overwriting any file.
    originals = []
    for index, entry in enumerate(entries):
        path = transaction_file(repo, entry["path"])
        original = journal / f"{index}.original"
        if file_hash(original) != entry["before"]:
            raise ValueError("An original file in the article recovery record is missing or damaged.")
        current = file_hash(path)
        if current == entry["before"] or (journal / f"{index}.new").is_file():
            continue  # The replacement was never installed, or rollback already restored it.
        if current != entry["after"]:
            raise ValueError(f"{entry['path']} was edited outside KB Forge during recovery.")
        originals.append((path, original, entry["before"]))
    for path, original, before in reversed(originals):
        if before is None:
            path.unlink()
        else:
            # Keep the preimage until the entire rollback has succeeded.
            undo = original.with_suffix(".undo")
            copyfile(original, undo)
            os.replace(undo, path)
    parents = {transaction_file(repo, entry["path"]).parent for entry in entries if entry["new_parent"]}
    for parent in sorted(parents, key=lambda path: -len(path.parts)):
        if parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()


def install_article_files(repo, updates, *, expected=None, owner=""):
    """Stage replacements and preimages before changing any file. The caller holds the writer lock."""
    registry = repo.path("registry")
    require_clean(registry)
    journal = registry / JOURNAL
    with TemporaryDirectory(dir=registry, prefix=".article-stage-", ignore_cleanup_errors=True) as work:
        staging = Path(work) / "pending"
        staging.mkdir()
        entries = []
        for index, (path, data) in enumerate(updates.items()):
            relative = path.relative_to(repo.root).as_posix()
            transaction_file(repo, relative)
            if relative.startswith("registry/") and not relative.startswith("registry/revision-proposals/") and not owner:
                raise ValueError("Registry changes require an authorized transfer transaction.")
            before = file_hash(path)
            if expected is not None and before != expected[path]:
                raise ValueError(f"{relative} changed before the update could finish.")
            if before is not None:
                original = staging / f"{index}.original"
                copyfile(path, original)
                if file_hash(original) != before:
                    raise ValueError(f"{relative} changed while creating its recovery copy.")
            replacement = staging / f"{index}.new"
            if isinstance(data, Path):
                copyfile(data, replacement)
            else:
                replacement.write_bytes(data)
            entries.append({"path": relative, "before": before, "after": file_hash(replacement),
                            "new_parent": not path.parent.exists()})
        write_json(staging / "changes.json", {"version": 1, "files": entries, "owner": owner})
        staging.rename(journal)
        try:
            for index, (path, entry) in enumerate(zip(updates, entries)):
                if file_hash(path) != entry["before"]:
                    raise ValueError(f"{entry['path']} changed before the update could finish.")
                if entry["new_parent"]:
                    path.parent.mkdir(exist_ok=True)
                os.replace(journal / f"{index}.new", path)
            journal.rename(Path(work) / "completed")
        except BaseException:
            try:
                restore_originals(repo, journal, entries)
                journal.rename(Path(work) / "rolled-back")
            except (OSError, ValueError) as failure:
                raise ValueError(f"{RECOVERY_REQUIRED} {failure}") from failure
            raise


def recover_article_update(repo):
    from .renumber import id_operation

    with id_operation(repo, allow_recovery=True):
        journal = repo.path("registry", JOURNAL)
        if not os.path.lexists(journal):
            return False
        if journal.is_symlink() or not journal.is_dir():
            raise ValueError("Use the original, unlinked article recovery directory.")
        record = read_mapping((journal / "changes.json").read_text(encoding="utf-8"))
        if record.get("version") != 1 or not isinstance(record.get("files"), list):
            raise ValueError("The article recovery record is unrecognized. Keep a copy of it and restore from backup.")
        with TemporaryDirectory(dir=journal.parent, prefix=".article-stage-", ignore_cleanup_errors=True) as work:
            restore_originals(repo, journal, record["files"])
            journal.rename(Path(work) / "rolled-back")
        return True
