"""Export published editions alongside verified, linked originals."""

from contextlib import suppress
from dataclasses import dataclass
from hashlib import file_digest, sha256
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from shutil import copyfileobj

from .importing import tree_fingerprint
from .pdf import export_pdf, pdf_filename
from .presentation import original_mode
from .renumber import id_operation
from .repository import load_article
from .source_catalog import export_key, resolved_original, source_folder_exports
from .source_profiles import normalized_label, profiles


@dataclass(frozen=True)
class FolderExport:
    article: Path
    original: Path
    destination: Path
    revision: int
    article_fingerprint: str
    location_id: int
    source_id: int
    source_fingerprint: str


def checked_export(path, fingerprint):
    if not fingerprint or path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest() == fingerprint


def plan_exports(catalog, db, profile, article_ids, *, include_originals=False):
    label = normalized_label(profile)
    key = next((row["key"] for row in profiles(db) if label in (row["key"], row["normalized_label"])), None)
    if key is None:
        raise ValueError("Choose an existing source profile for folder publication.")
    selected = catalog.matching_ids(db, profile=key)
    receipts = source_folder_exports(db)
    planned, existing, conflicts = {}, set(), set()
    for source_id, article_id, language in db.execute(
        "SELECT record_id, article_id, language FROM article_links ORDER BY record_id, article_id, language"
    ):
        if source_id not in selected or (article_ids and article_id not in article_ids):
            continue
        path = catalog.repo.article_path(article_id, language)
        if not path.is_file():
            continue
        metadata, _ = load_article(path)
        if metadata.get("status") != "published":
            continue
        if original_mode(catalog.repo, metadata) and not include_originals:
            continue
        filename = pdf_filename(article_id, f"{language} r{metadata['revision']} {metadata['title']}")
        fingerprint = tree_fingerprint(path.parent)
        for location in catalog.locations(db, source_id):
            if location["status"] != "available" or not location["sha256"]:
                continue
            original = resolved_original(location["permitted_root"], location["relative_path"])
            destination = original.parent / filename
            destination_key = export_key(destination)
            if destination_key in planned or destination in existing or destination in conflicts:
                continue
            if os.path.lexists(destination):
                bucket = existing if checked_export(destination, receipts.get(destination_key)) else conflicts
                bucket.add(destination)
                continue
            planned[destination_key] = FolderExport(path, original, destination, metadata["revision"], fingerprint,
                                                     location["id"], source_id, location["sha256"])
    return planned, existing, conflicts


def write_new_pdf(destination, staged):
    temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix=".kbforge-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            with staged.open("rb") as stream:
                copyfileobj(stream, output)
            output.flush()
            os.fsync(output.fileno())
        if os.name == "nt":
            # Windows rename fails if another file already owns this name.
            temporary.rename(destination)
        else:
            os.link(temporary, destination)
    finally:
        if temporary:
            with suppress(FileNotFoundError):
                temporary.unlink()


def apply_exports(catalog, profile, article_ids, preview, *, include_originals=False):
    repo = catalog.repo
    completed = 0
    with catalog.lock(), id_operation(repo):
        catalog.initialize()
        with catalog.connect(write=True) as db, TemporaryDirectory(dir=catalog.directory) as staging:
            planned, _, _ = plan_exports(catalog, db, profile, article_ids, include_originals=include_originals)
            if planned != preview:
                raise ValueError("The article or destination changed. Run a fresh folder publication preview.")
            rendered = {}
            for entry in planned.values():
                if entry.article not in rendered:
                    data = export_pdf(repo, entry.article)
                    temporary = Path(staging) / f"{len(rendered)}.pdf"
                    temporary.write_bytes(data)
                    rendered[entry.article] = temporary, sha256(data).hexdigest()
            if plan_exports(catalog, db, profile, article_ids, include_originals=include_originals)[0] != planned:
                raise ValueError("The article or destination changed while rendering. Run a fresh preview.")
            for entry in planned.values():
                with catalog.original(catalog.location(db, entry.source_id, entry.location_id)):
                    pass
            for key, entry in planned.items():
                staged, checksum = rendered[entry.article]
                try:
                    # Save the expected bytes before installing so a retry can recognize a completed write.
                    with db:
                        db.execute(
                            "INSERT INTO source_folder_exports VALUES (?, ?, ?, ?, ?) ON CONFLICT(destination) "
                            "DO UPDATE SET sha256=excluded.sha256, article_id=excluded.article_id, "
                            "language=excluded.language, revision=excluded.revision",
                            (key, checksum, entry.article.parent.name, entry.article.stem, entry.revision),
                        )
                    write_new_pdf(entry.destination, staged)
                except OSError as error:
                    raise ValueError(f"{completed} PDFs saved before stopping at {entry.destination}: {error}") from error
                completed += 1
    return completed


def publish_beside(catalog, profile, article_ids, *, apply, include_originals=False):
    with catalog.connect() as db:
        planned, existing, conflicts = plan_exports(catalog, db, profile, article_ids, include_originals=include_originals)
    for entry in planned.values():
        print(f"{entry.original} → {entry.destination}")
    for path in sorted(conflicts):
        print(f"Destination already occupied: {path}")
    print(f"{len(planned)} ready, {len(existing)} already exported, {len(conflicts)} occupied destinations.")
    if apply and planned and input("Type PUBLISH to save these PDFs: ").strip() == "PUBLISH":
        count = apply_exports(catalog, profile, article_ids, planned, include_originals=include_originals)
        print(f"Saved {count} PDFs to their local source folders.")
        print("Cloud synchronization status: unverified.")
