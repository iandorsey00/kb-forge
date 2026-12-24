"""Round-trip Markdown proposals against a collection-local export baseline."""

from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_IFDIR, S_IFMT, S_IFREG
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as CompressionError

from .article_changes import PROPOSAL_BATCHES, PROPOSAL_ID, install_article_files, transaction_file
from .history import snapshot
from .importing import (MAX_EXPANDED, MAX_MARKDOWN, MAX_SOURCE, digest, filesystem_link,
                        tree_fingerprint)
from .renumber import id_operation
from .repository import TOKEN, article_source, parse_article, read_mapping, record_article_edit, write_json

MAX_EDITIONS = 4096
MANIFEST = "manifest.json"
DECISIONS = {"pending", "approved", "rejected"}
STALE_FORM = "This batch changed after you opened it. Review its current state and try again."
STALE_ARTICLE = "The article changed since export. Export it again and review a fresh proposal."


class ReviewBlocked(ValueError):
    def __init__(self, issues):
        super().__init__("Review the items below. No approved revisions were applied.")
        self.issues = issues


def batch_path(repo, batch_id):
    if not PROPOSAL_ID.fullmatch(batch_id):
        raise ValueError("Choose a saved revision batch.")
    return transaction_file(repo, f"registry/{PROPOSAL_BATCHES}/{batch_id}/batch.json")


def read_batch(repo, batch_id):
    path = batch_path(repo, batch_id)
    if not path.is_file() or filesystem_link(path):
        raise ValueError("This revision batch is unavailable in the open collection.")
    data = path.read_bytes()
    batch = read_mapping(data.decode("utf-8"))
    if batch.get("version") != 1 or batch.get("id") != batch_id:
        raise ValueError("This revision batch has an unsupported format.")
    return batch, sha256(data).hexdigest()


def batch_ids(repo):
    folder = repo.path("registry", PROPOSAL_BATCHES)
    if folder.resolve() != folder:
        raise ValueError("Revision proposals require an unlinked storage folder.")
    states = (path / "batch.json" for path in folder.glob("*")
              if PROPOSAL_ID.fullmatch(path.name) and path.is_dir() and not filesystem_link(path))
    files = (path for path in states if path.is_file() and not filesystem_link(path))
    return [path.parent.name for path in sorted(files, key=lambda item: item.stat().st_mtime, reverse=True)]


def article_payload(folder, article_id, *, proposed=False):
    if not TOKEN.fullmatch(article_id):
        raise ValueError("Choose a valid article ID.")
    suffix = ".proposal.json" if proposed else ".json"
    path = folder / (article_id + suffix)
    if path.exists() and (filesystem_link(path) or not path.is_file()):
        raise ValueError("The saved Markdown payload must be a regular file.")
    return path


def read_editions(folder, article_id, *, proposed=False):
    return read_mapping(article_payload(folder, article_id, proposed=proposed).read_text(encoding="utf-8"))


def source_editions(folder, article_id, editions):
    originals = read_editions(folder, article_id)
    if any(sha256(originals[language].encode("utf-8")).hexdigest() != edition["fingerprint"]
           for language, edition in editions.items()):
        raise ValueError("Saved export content changed outside KB Forge. Export a fresh batch.")
    return originals


def review_editions(folder, article_id, article):
    editions = article["editions"]
    originals = source_editions(folder, article_id, editions)
    proposed = read_editions(folder, article_id, proposed=True)
    if proposed.keys() != editions.keys() or any(
        sha256(proposed[language].encode("utf-8")).hexdigest() != edition["proposal_fingerprint"]
        for language, edition in editions.items()
    ):
        raise ValueError("Saved proposal content changed outside the review screen. Export a fresh batch.")
    return originals, proposed


def manifest(batch):
    return {"version": 1, "batch": batch["id"], "editions": {
        f"markdown/{article_id}/{language}.md": edition["revision"]
        for article_id, article in batch["articles"].items()
        for language, edition in article["editions"].items()
    }}


def export_zip(batch, folder):
    if batch["stage"] != "exported":
        raise ValueError("This batch already has proposals. Export a new batch to run another edit.")
    output = BytesIO()
    metadata = json.dumps(manifest(batch), ensure_ascii=False, indent=2).encode("utf-8")
    total = len(metadata)
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, metadata)
        for article_id, article in batch["articles"].items():
            editions = source_editions(folder, article_id, article["editions"])
            for language in article["editions"]:
                data = editions[language].encode("utf-8")
                total += len(data)
                if total > MAX_EXPANDED:
                    raise ValueError("The expanded ZIP exceeds 48 MiB. Export fewer editions.")
                archive.writestr(f"markdown/{article_id}/{language}.md", data)
    if output.tell() > MAX_SOURCE:
        raise ValueError("The ZIP exceeds 16 MiB. Export fewer editions.")
    return output.getvalue()


def selected_paths(repo, selection):
    for key in sorted(set(selection)):
        article_id, _, language = key.partition("/")
        yield repo.article_path(article_id, language)


def create_export(repo, selection, *, all_editions=False, transform=None):
    with id_operation(repo):
        if all_editions:
            paths = sorted(repo.path("articles").glob("*/*.md"))
        else:
            paths = list(selected_paths(repo, selection))
        if transform and not paths:
            return "", None
        if not 1 <= len(paths) <= MAX_EDITIONS:
            raise ValueError(f"Select between 1 and {MAX_EDITIONS:,} language editions to export.")
        batch_id = uuid4().hex
        batch = {"version": 1, "id": batch_id, "generation": 0,
                 "stage": "review" if transform else "exported",
                 "created": datetime.now(timezone.utc).isoformat(), "articles": {}}
        sources = {}
        proposals = {}
        total = 0
        filenames = set()
        for path in paths:
            article_id, language = path.parent.name, path.stem
            key = f"{article_id}/{language}.md"
            if key.casefold() in filenames:
                raise ValueError(f"Conflicting edition filename: {key}.")
            filenames.add(key.casefold())
            if (repo.article_path(article_id, language) != path or not path.is_file()
                    or path.parent.resolve() != path.parent or filesystem_link(path)
                    or language not in repo.config["languages"]):
                raise ValueError(f"Repair the unavailable or linked edition before export: {key}.")
            article = batch["articles"].get(article_id)
            tree = article["tree"] if article else tree_fingerprint(path.parent)
            with path.open("rb") as stream:
                data = stream.read(MAX_MARKDOWN + 1)
            if len(data) > MAX_MARKDOWN:
                raise ValueError("Use Markdown editions up to 512 KiB each and 48 MiB in total.")
            source = data.decode("utf-8")
            metadata, body = parse_article(source)
            if (metadata.get("id") != article_id or metadata.get("language") != language
                    or type(metadata.get("revision")) is not int or metadata["revision"] < 1):
                raise ValueError(f"Correct the ID, language or revision before export: {key}.")
            edition = {"revision": metadata["revision"], "fingerprint": sha256(data).hexdigest()}
            if transform:
                revised = transform(metadata, body)
                if revised == body:
                    continue
                edition["proposal_fingerprint"] = sha256(revised.encode("utf-8")).hexdigest()
                proposals.setdefault(article_id, {})[language] = revised
            total += len(data)
            if total > MAX_EXPANDED:
                raise ValueError("Use Markdown editions up to 512 KiB each and 48 MiB in total.")
            article = batch["articles"].setdefault(article_id, {
                "tree": tree, "editions": {}, "title": metadata.get("title") or article_id,
            })
            if transform:
                article["decision"] = "pending"
            article["editions"][language] = edition
            sources.setdefault(article_id, {})[language] = source
        if not sources:
            return "", None
        for article_id, article in batch["articles"].items():
            if tree_fingerprint(repo.path("articles", article_id)) != article["tree"]:
                raise ValueError("An article changed during export. Try again.")
        path = batch_path(repo, batch_id)
        path.parent.parent.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=path.parent.parent, prefix=".export-") as work:
            folder = Path(work) / "batch"
            folder.mkdir()
            for article_id, editions in sources.items():
                write_json(article_payload(folder, article_id), editions)
            for article_id, editions in proposals.items():
                write_json(article_payload(folder, article_id, proposed=True), editions)
            data = None if transform else export_zip(batch, folder)
            write_json(folder / path.name, batch)
            folder.rename(path.parent)
        return batch_id, data


def propose_contents_cleanup(repo):
    from .contents import remove_static_contents
    from .pdf import toc_depth
    from .presentation import presentation

    depth = toc_depth(repo)
    if not depth:
        return ""

    def transform(metadata, body):
        if presentation(repo, metadata).get("presentation", "article") == "article":
            return remove_static_contents(body, depth)
        return body

    batch_id, _ = create_export(repo, (), all_editions=True, transform=transform)
    return batch_id


def proposal_zip_prefix(entries):
    manifests = [entry.orig_filename for entry in entries if not entry.is_dir()
                 and entry.orig_filename.rsplit("/", 1)[-1] == MANIFEST]
    if len(manifests) != 1:
        raise ValueError("Include exactly one manifest.json in the proposal ZIP.")
    root, separator, _ = manifests[0].rpartition("/")
    if separator and any(not part or part.endswith((".", " "))
                         or any(char in '\\<>:"|?*' or ord(char) < 32 for char in part)
                         for part in root.split("/")):
        raise ValueError("The folder containing manifest.json has an unsafe ZIP path.")
    return root + separator


def read_upload(data, expected):
    """Read only the manifest and Markdown paths exported for this batch."""
    if not 0 < len(data) <= MAX_SOURCE:
        raise ValueError("Choose a proposal ZIP up to 16 MiB.")
    files = {MANIFEST, *expected["editions"]}
    folders = {prefix for name in expected["editions"]
               for prefix in ("markdown", name.rsplit("/", 1)[0])}
    seen = set()
    results = {}
    total = 0
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            prefix = proposal_zip_prefix(entries)
            if len(entries) > len(files) + len(folders) + prefix.count("/"):
                raise ValueError("The proposal ZIP has unexpected entries.")
            for entry in entries:
                name = entry.orig_filename.removesuffix("/")
                mode = S_IFMT(entry.external_attr >> 16)
                if (name.casefold() in seen or entry.flag_bits & 1
                        or entry.external_attr & FILE_ATTRIBUTE_REPARSE_POINT
                        or mode not in (0, S_IFDIR if entry.is_dir() else S_IFREG)
                        or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                    raise ValueError(f"Unsafe or unsupported ZIP entry: {name!r}.")
                seen.add(name.casefold())
                inside = name.startswith(prefix)
                relative = name.removeprefix(prefix)
                if (entry.is_dir() and entry.file_size == 0
                        and (prefix.startswith(name + "/") or (inside and relative in folders))):
                    continue
                if not inside or entry.is_dir() or relative not in files:
                    raise ValueError(f"Unexpected proposal ZIP entry: {name!r}.")
                limit = min(MAX_EXPANDED - total, MAX_EXPANDED if relative == MANIFEST else MAX_MARKDOWN)
                if entry.file_size > limit:
                    raise ValueError("The proposal ZIP exceeds the Markdown or expanded size limit.")
                with archive.open(entry) as stream:
                    payload = stream.read(limit + 1)
                if len(payload) != entry.file_size:
                    raise ValueError("A proposal ZIP entry did not match its declared size.")
                total += len(payload)
                results[relative] = payload.decode("utf-8")
    except (BadZipFile, RuntimeError, NotImplementedError, EOFError, CompressionError) as error:
        raise ValueError("The proposal ZIP could not be read. Use a fresh KB Forge export.") from error
    try:
        received = read_mapping(results.pop(MANIFEST, ""))
        valid = digest(received) == digest(expected)
    except (ValueError, RecursionError):
        valid = False
    if not valid:
        raise ValueError("Keep the original manifest and upload this ZIP to its export batch.")
    return results


def current_batch(repo, batch_id, generation, stage):
    batch, fingerprint = read_batch(repo, batch_id)
    if str(batch["generation"]) != generation or (stage and batch["stage"] != stage):
        raise ValueError(STALE_FORM)
    return batch, fingerprint


def save_batch(repo, batch):
    batch["generation"] += 1
    write_json(batch_path(repo, batch["id"]), batch)


def stage_upload(repo, batch_id, generation, data):
    with id_operation(repo):
        batch, _ = current_batch(repo, batch_id, generation, "exported")
        files = read_upload(data, manifest(batch))
        folder = batch_path(repo, batch_id).parent
        changes = {}
        bodies = {}
        for article_id, article in batch["articles"].items():
            incoming = {language: text for language in article["editions"]
                        if (text := files.get(f"markdown/{article_id}/{language}.md")) is not None}
            if not incoming:
                continue
            originals = source_editions(folder, article_id, article["editions"])
            proposed = changed_bodies(article_id, originals, incoming)
            if proposed:
                editions = {language: {**article["editions"][language],
                                       "proposal_fingerprint": sha256(body.encode("utf-8")).hexdigest()}
                            for language, body in proposed.items()}
                changes[article_id] = {**article, "decision": "pending", "editions": editions}
                bodies[article_id] = proposed
        if not changes:
            raise ValueError("The ZIP contains no Markdown changes. Edit an exported edition and try again.")
        for article_id, proposed in bodies.items():
            write_json(article_payload(folder, article_id, proposed=True), proposed)
        batch.update(stage="review", articles=changes)
        save_batch(repo, batch)


def changed_bodies(article_id, originals, incoming):
    proposed = {}
    for language, text in incoming.items():
        metadata, original = parse_article(originals[language])
        try:
            proposed_metadata, body = parse_article(text)
            if digest(metadata) != digest(proposed_metadata):
                raise ValueError("Keep the exported front matter and edit only the Markdown body.")
        except (ValueError, RecursionError) as error:
            raise ValueError(f"{article_id} ({language}): {error}") from error
        if body != original:
            proposed[language] = body
    return proposed


def article_conflict(repo, article_id, article):
    try:
        if tree_fingerprint(repo.path("articles", article_id)) == article["tree"]:
            return ""
    except (OSError, ValueError):
        pass
    return STALE_ARTICLE


def prepare_editions(repo, article_id, originals, proposed):
    changes = {}
    for language, body in proposed.items():
        metadata, original_body = parse_article(originals[language])
        record_article_edit(metadata, original_body)
        path = repo.article_path(article_id, language)
        changes[path] = metadata, body
    return changes


def validate_editions(repo, changes, *, include_other_editions=False):
    scope = set(changes)
    if include_other_editions:
        for folder in {path.parent for path in scope}:
            scope.update(folder.glob("*.md"))
    return repo.validate(replacements=changes, only_paths=scope, render_diagrams=False)


def decide(repo, batch_id, generation, article_id, decision):
    if decision not in DECISIONS:
        raise ValueError("Choose a review decision.")
    with id_operation(repo):
        batch, _ = current_batch(repo, batch_id, generation, "review")
        article = batch["articles"][article_id]
        if article["decision"] == "applied":
            raise ValueError("This article's approved revisions were already applied.")
        if decision == "approved" and (conflict := article_conflict(repo, article_id, article)):
            raise ValueError(conflict)
        article["decision"] = decision
        save_batch(repo, batch)


def discard(repo, batch_id, generation):
    with id_operation(repo):
        current_batch(repo, batch_id, generation, None)
        folder = batch_path(repo, batch_id).parent
        with TemporaryDirectory(dir=folder.parent, prefix=".discard-") as work:
            folder.rename(Path(work) / "batch")


def apply_approved(repo, batch_id, generation, note):
    with id_operation(repo):
        batch, fingerprint = current_batch(repo, batch_id, generation, "review")
        approved = {key: article for key, article in batch["articles"].items()
                    if article["decision"] == "approved"}
        if not approved:
            raise ValueError("Approve at least one article before applying revisions.")
        if not note and repo.config.get("workspace", {}).get("require_revision_note") is True:
            raise ValueError("Enter a revision note before applying the approved articles.")
        issues = [(key, conflict) for key, article in approved.items()
                  if (conflict := article_conflict(repo, key, article))]
        if issues:
            raise ReviewBlocked(issues)
        state = batch_path(repo, batch_id)
        changes = {}
        for key, article in approved.items():
            originals, proposed = review_editions(state.parent, key, article)
            changes.update(prepare_editions(repo, key, originals, proposed))
        issues = [(relative.split("/")[1], f"{relative}: {message}")
                  for severity, relative, message in validate_editions(repo, changes) if severity == "Error"]
        if issues:
            raise ReviewBlocked(issues)
        updates = {path: article_source(metadata, body, raw_body=True).encode("utf-8")
                   for path, (metadata, body) in changes.items()}
        expected = {repo.article_path(key, language): edition["fingerprint"]
                    for key, article in approved.items() for language, edition in article["editions"].items()}
        # Include the saved review decisions in the same recoverable write as the articles.
        # Retrying after a crash cannot advance a revision twice.
        for key in approved:
            batch["articles"][key]["decision"] = "applied"
        batch["generation"] += 1
        updates[state] = (json.dumps(batch, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        expected[state] = fingerprint
        with ExitStack() as recovery:
            for key, article in approved.items():
                recovery.enter_context(snapshot(repo, key, note or f"Before applying revision proposals ({batch_id[:8]})",
                                                expected=article["tree"], kind="proposal"))
            issues = [(key, conflict) for key, article in approved.items()
                      if (conflict := article_conflict(repo, key, article))]
            if issues:
                raise ReviewBlocked(issues)
            install_article_files(repo, updates, expected=expected)
        return len(approved)
