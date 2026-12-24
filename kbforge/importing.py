"""Read bounded article inputs and share one preview/confirmation workflow."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from hashlib import file_digest, sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import shutil
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_IFDIR, S_IFREG, S_IFMT
from unicodedata import normalize
from urllib.parse import unquote, urlsplit
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

from .catalog import group_values
from .collection_files import collection_staging
from .local_settings import local_process_lock
from .renumber import LINKS, id_operation
from .history import write_manifest
from .presentation import MAX_ORIGINAL_PDF, PDF_ASSET
from .repository import (
    ASSET, IMAGE_TYPES, INITIAL_BODY, LIST_FIELDS, TOKEN, atomic_text,
    load_article, markdown_nodes, pandoc, read_mapping, record_article_edit, save_article, write_json,
)
from .svg import MAX_IMAGE_BYTES

MAX_SOURCE = 16 * 1024 * 1024
MAX_EXPANDED = 48 * 1024 * 1024
MAX_MARKDOWN = 512 * 1024
MAX_ENTRIES = 256
MAX_EDITIONS = 24
NEXT = "$next_number"
NAME = re.compile(r"[^\W_][\w. -]{0,119}")
DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)
TRACKED = {"id", "revision", "updated_on", "status", "previous_ids", INITIAL_BODY}


@dataclass(frozen=True)
class Source:
    editions: dict
    assets: dict
    origin: str = ""


@dataclass
class Plan:
    article_id: str
    mode: str
    findings: list
    duplicates: list
    editions: dict
    signature: str
    source_fingerprint: str
    destination_fingerprint: str
    unchanged: bool

    def permitted(self, separate=False):
        return not any(level == "Error" for level, _, _ in self.findings) and (
            self.mode == "update" or not self.duplicates or separate
        )


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def safe_yaml(text):
    try:
        import yaml
    except ImportError as error:
        raise ValueError("Install YAML import support with python -m pip install -r requirements-import.txt, or use JSON front matter.") from error

    class Loader(yaml.SafeLoader):
        depth = 0
        nodes = 0

        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent) or self.peek_event().anchor is not None:
                raise ValueError("YAML anchors and aliases are unsupported. Write values explicitly.")
            self.nodes += 1
            self.depth += 1
            if self.nodes > 1000 or self.depth > 24:
                raise ValueError("YAML metadata is too complex.")
            try:
                return super().compose_node(parent, index)
            finally:
                self.depth -= 1

        def construct_mapping(self, node, deep=False):
            result = {}
            for raw_key, raw_value in node.value:
                key = self.construct_object(raw_key, deep=deep)
                if not isinstance(key, str) or key in result:
                    raise ValueError("YAML metadata keys must be unique strings.")
                result[key] = self.construct_object(raw_value, deep=deep)
            return result

    Loader.add_constructor("tag:yaml.org,2002:timestamp", lambda loader, node: loader.construct_scalar(node))
    try:
        value = yaml.load(text, Loader=Loader)
        if not isinstance(value, dict):
            raise ValueError("Expected a front matter mapping.")
        # Ignore YAML-specific container tags and other non-JSON values.
        return read_mapping(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (yaml.YAMLError, TypeError, RecursionError) as error:
        raise ValueError("Invalid YAML front matter. Use a mapping with ordinary JSON-compatible values.") from error


def portable_markdown(data):
    if len(data) > MAX_MARKDOWN:
        raise ValueError("Each Markdown edition may be at most 512 KiB.")
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if not re.match(r"^---[ \t]*\n", text):
        return {}, text
    parts = re.split(r"(?m)^(?:---|\.\.\.)[ \t]*\n", text, maxsplit=2)
    if len(parts) != 3 or len(parts[1].encode("utf-8")) > 65536:
        raise ValueError("Close the front matter and keep it under 64 KiB.")
    try:
        metadata = read_mapping(parts[1])
    except json.JSONDecodeError:
        metadata = safe_yaml(parts[1])
    except RecursionError:
        raise ValueError("Front matter is too deeply nested.") from None
    return metadata, parts[2]


def asset_bytes(name, data):
    if PDF_ASSET.fullmatch(name):
        if not 0 < len(data) <= MAX_ORIGINAL_PDF or b"%PDF-" not in data[:1024]:
            raise ValueError(f"Invalid original PDF: {name}.")
        return data
    if not ASSET.fullmatch(name) or not 0 < len(data) <= MAX_IMAGE_BYTES:
        raise ValueError(f"Invalid asset name or size: {name}. Use a lowercase image filename up to 8 MiB.")
    if not IMAGE_TYPES[name.rsplit(".", 1)[1]](data):
        raise ValueError(f"Invalid image data: {name}.")
    return data


def filesystem_link(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def check_name(part):
    if not NAME.fullmatch(part) or part.endswith((".", " ")) or DEVICE.match(part):
        raise ValueError(f"Unsafe package entry: {part!r}.")


def article_entries(files):
    """Accept one or several export folders plus optional export-only PDFs."""
    if any(parts[0] == "markdown" for parts in files):
        groups = {}
        for parts, data in files.items():
            if (len(parts) == 3 and parts[0] == "pdf" or len(parts) == 2 and parts[0] == "branding"):
                if parts[-1].endswith(".pdf") and data.startswith(b"%PDF-"):
                    continue
            if parts[0] != "markdown" or len(parts) < 3 or not TOKEN.fullmatch(parts[1]):
                raise ValueError(f"Unexpected package entry: {'/'.join(parts)}.")
            groups.setdefault(parts[1], {})[parts[2:]] = data
        return groups
    if all(len(parts) > 1 for parts in files) and len({parts[0] for parts in files}) == 1:
        files = {parts[1:]: data for parts, data in files.items()}
    return {"Article": files}


def load_sources(path=None, *, filename=None, data=None):
    """Read files without extracting uploaded archives or following links."""
    if path is not None:
        path = Path(path)
        if (path.exists() or path.is_symlink()) and filesystem_link(path):
            raise ValueError("Import sources may not be symbolic links.")
        filename = path.name
        if not path.is_dir():
            if not path.is_file():
                raise ValueError("Choose a Markdown file, ZIP archive, or article directory.")
            with path.open("rb") as stream:
                data = stream.read(MAX_SOURCE + 1)
    files = {}
    names = set()
    spellings = {}
    total = 0

    def insert(parts, size, read):
        nonlocal total
        for index, part in enumerate(parts, 1):
            check_name(part)
            prefix = "/".join(parts[:index])
            if spellings.setdefault(prefix.casefold(), prefix) != prefix:
                raise ValueError(f"Conflicting case in package path: {prefix}.")
        key = "/".join(parts).casefold()
        if key in names or len(files) >= MAX_ENTRIES:
            raise ValueError("The package contains duplicate paths or too many entries.")
        suffix = PurePosixPath(parts[-1]).suffix.lower()
        limits = {".md": MAX_MARKDOWN, ".pdf": MAX_SOURCE}
        limits.update({f".{ext}": MAX_IMAGE_BYTES for ext in IMAGE_TYPES})
        if suffix not in limits or size > limits[suffix] or total + size > MAX_EXPANDED:
            raise ValueError(f"Unexpected file type or size: {'/'.join(parts)}.")
        names.add(key)
        total += size
        contents = read(size + 1)
        if len(contents) != size:
            raise ValueError("A package file changed or its archive size is invalid.")
        files[parts] = contents

    if data is None:
        # Iterate actual children with a fixed maximum nesting depth.
        todo = [(path, ())]
        visited = 0
        while todo:
            folder, parent = todo.pop()
            for item in folder.iterdir():
                visited += 1
                if visited > MAX_ENTRIES or filesystem_link(item):
                    raise ValueError("Package has too many entries or contains a symbolic link.")
                check_name(item.name)
                parts = (*parent, item.name)
                if item.is_dir() and len(parts) <= 3:
                    todo.append((item, parts))
                elif item.is_file():
                    with item.open("rb") as stream:
                        insert(parts, item.stat().st_size, stream.read)
                else:
                    raise ValueError(f"Unexpected package entry: {item.name}.")
    elif len(data) > MAX_SOURCE:
        raise ValueError("Choose a source file up to 16 MiB.")
    elif filename.lower().endswith(".md"):
        insert((filename,), len(data), lambda _: data)
    elif filename.lower().endswith(".zip"):
        try:
            with ZipFile(BytesIO(data)) as archive:
                entries = archive.infolist()
                seen = set()
                if len(entries) > MAX_ENTRIES:
                    raise ValueError("The ZIP has too many entries.")
                for entry in entries:
                    raw_name = entry.orig_filename.removesuffix("/")
                    parts = tuple(raw_name.split("/"))
                    for part in parts:
                        check_name(part)
                    key = raw_name.casefold()
                    mode = S_IFMT(entry.external_attr >> 16)
                    if (key in seen or len(parts) > 4 or entry.flag_bits & 1
                            or mode not in (0, S_IFDIR if entry.is_dir() else S_IFREG)
                            or entry.external_attr & FILE_ATTRIBUTE_REPARSE_POINT
                            or entry.compress_type not in (ZIP_DEFLATED, ZIP_STORED)):
                        raise ValueError(f"Unsafe or unsupported ZIP entry: {raw_name!r}.")
                    seen.add(key)
                    if entry.is_dir():
                        if entry.file_size or not all(part in ("markdown", "assets", "branding", "pdf")
                                                      or TOKEN.fullmatch(part) for part in parts):
                            raise ValueError(f"Unexpected ZIP directory: {raw_name!r}.")
                        continue
                    with archive.open(entry) as stream:
                        insert(parts, entry.file_size, stream.read)
                for parts in files:
                    if any("/".join(parts[:index]).casefold() in names for index in range(1, len(parts))):
                        raise ValueError("A ZIP path is both a directory and a file.")
        except (BadZipFile, RuntimeError, NotImplementedError, EOFError) as error:
            raise ValueError("The ZIP could not be verified. Export a new unencrypted ZIP.") from error
    else:
        raise ValueError("Choose a Markdown file or ZIP archive.")

    if not files:
        raise ValueError("There are no article files in the source.")
    sources = {}
    for label, items in article_entries(files).items():
        editions, assets = {}, {}
        for parts, contents in items.items():
            if len(parts) == 2 and parts[0] == "assets":
                assets[parts[1]] = asset_bytes(parts[1], contents)
            elif len(parts) == 1 and parts[0].lower().endswith(".md"):
                portable_markdown(contents)
                editions[parts[0]] = contents
            else:
                raise ValueError(f"Unexpected article entry: {'/'.join(parts)}.")
        if not editions or len(editions) > MAX_EDITIONS:
            raise ValueError("Each article package needs 1–24 Markdown editions.")
        sources[label] = Source(editions, assets)
    return sources


def normalize_text(text):
    return " ".join(normalize("NFKC", text).casefold().split())


def normalized_markdown(body):
    return normalize("NFC", body.replace("\r\n", "\n").replace("\r", "\n")).strip("\n")


def asset_fingerprints(assets):
    return sorted((name, sha256(data).hexdigest()) for name, data in assets.items())


def tree_fingerprint(folder, *, ignore_manifest=False):
    if not folder.exists():
        return ""
    if filesystem_link(folder):
        raise ValueError("Repair the linked article folder before changing it.")
    files = []
    for path in sorted(folder.rglob("*")):
        if ignore_manifest and path == folder / ".revision.json":
            continue
        if filesystem_link(path) or not (path.is_file() or path.is_dir()):
            raise ValueError("Repair symbolic links or special files before changing this article.")
        if path.is_file():
            with path.open("rb") as stream:
                files.append((path.relative_to(folder).as_posix(), file_digest(stream, "sha256").hexdigest()))
    return digest(files)


def image_refs(body):
    return {Path(unquote(urlsplit(item["c"][-1][0]).path)).name
            for item in markdown_nodes(json.loads(pandoc(body, "json")))
            if item["t"] == "Image"}


def match_duplicates(repo, incoming, assets, source_id, source_fingerprint, receipts):
    matches = {}
    matched_previous = set()
    target_receipts = {key for key in receipts.get(source_fingerprint, []) if isinstance(key, str)}
    supplied_assets = asset_fingerprints(assets)
    prepared = [(proposal.get("language"), normalize_text(str(proposal.get("title", ""))), normalized_markdown(content))
                for proposal, content in incoming.values()]
    for path, meta, body, error in repo.scan():
        if error:
            continue
        article_id = path.parent.name
        reasons = matches.setdefault(article_id, set())
        if source_id and article_id.casefold() == source_id.casefold():
            reasons.add("Same article ID")
        previous = meta.get("previous_ids", [])
        previous = {value.casefold() for value in previous if isinstance(value, str)} if isinstance(previous, list) else set()
        if source_id and source_id.casefold() in previous:
            reasons.add("Previous article ID")
        earlier = {key for key in target_receipts if key.casefold() in previous}
        matched_previous.update(earlier)
        if article_id in target_receipts or earlier:
            reasons.add("Previously imported from this source")
        left = normalized_markdown(body)
        title = normalize_text(str(meta.get("title", "")))
        for language, right_title, right in prepared:
            if title and right_title and title == right_title:
                reasons.add("Exact title")
            elif min(len(title), len(right_title)) >= 10 and SequenceMatcher(None, title[:200], right_title[:200]).ratio() >= .85:
                reasons.add("Similar title")
            if not left or not right or language != meta.get("language"):
                continue
            a = set(normalize_text(left[:24000]).split())
            b = set(normalize_text(right[:24000]).split())
            words = a | b
            similar = bool(words) and min(len(left), len(right)) >= 100 and len(a & b) / len(words) >= .85
            if left == right or (similar and assets):
                paths = {p.name: p for p in (path.parent / "assets").glob("*")
                         if ASSET.fullmatch(p.name) and p.is_file() and not p.is_symlink()}
                local = {name: paths[name].read_bytes() for name in assets
                         if name in paths and paths[name].stat().st_size <= MAX_IMAGE_BYTES}
                if asset_fingerprints(local) == supplied_assets:
                    reasons.add("Exact Markdown and asset match" if left == right else "Matching assets")
                elif left == right:
                    reasons.add("Matching Markdown")
            if similar and left != right:
                reasons.add("Similar Markdown")
    result = [(key, sorted(reasons)) for key, reasons in matches.items() if reasons]
    missing = set(target_receipts) - {key for key, _ in result} - matched_previous
    return result + [(key, ["Previously imported and since removed"]) for key in sorted(missing)]



def recommended_matches(duplicates):
    for key, reasons in duplicates:
        picked = set(reasons) & {"Same article ID", "Previous article ID", "Previously imported from this source"}
        if "Exact title" in reasons:
            if "Exact Markdown and asset match" in reasons or "Matching Markdown" in reasons:
                picked.update(("Exact title",))
                picked.update(set(reasons) & {"Exact Markdown and asset match", "Matching Markdown"})
            elif {"Similar Markdown", "Matching assets"} <= set(reasons):
                picked.update(("Exact title", "Similar Markdown", "Matching assets"))
        if picked:
            yield key, sorted(picked)


def mapped_editions(repo, source, corrections, findings):
    editions = {}
    original_ids = set()
    first_language = repo.config["languages"][0]
    for name, data in source.editions.items():
        original, body = portable_markdown(data)
        if original.get("id") not in (None, "", NEXT):
            if not isinstance(original["id"], str) or not TOKEN.fullmatch(original["id"]):
                findings.append(("Warning", name, "The source ID is invalid. Use Import as new or correct the source metadata."))
            else:
                original_ids.add(original["id"])
        metadata = dict(original)
        language = Path(name).stem
        if language not in repo.config["languages"]:
            language = first_language
        metadata.setdefault("language", language)
        metadata.setdefault("title", Path(name).stem.replace("-", " ") if name != f"{language}.md" else "")
        for field, definition in repo.custom_fields.items():
            if "default" in definition:
                metadata.setdefault(field, definition["default"])
        article_type = metadata.get("type")
        if not isinstance(article_type, str) or article_type not in repo.templates:
            headings = set(re.findall(r"(?m)^##[ \t]+(.+?)[ \t]*#*[ \t]*$", body))
            scores = {kind: len(headings.intersection(template["sections"]))
                      for kind, template in repo.templates.items()}
            ordered = sorted(scores, key=lambda kind: -scores[kind])
            if ordered and (len(ordered) == 1 or scores[ordered[0]] > scores[ordered[1]]):
                metadata["type"] = ordered[0]
                if name not in corrections:
                    findings.append(("Warning", name, f"Proposed document type {ordered[0]}. Review its required headings."))
        if name in corrections:
            metadata, body = corrections[name]
        language = metadata.get("language")
        if not isinstance(language, str) or language not in repo.config["languages"]:
            findings.append(("Error", name, "Choose a configured language in the metadata."))
            continue
        if language in editions:
            findings.append(("Error", name, f"More than one edition uses {language}."))
            continue
        editions[language] = metadata, body
        if len(body.encode("utf-8")) > MAX_MARKDOWN:
            findings.append(("Error", name, "Keep the Markdown under 512 KiB."))
    if len(original_ids) > 1:
        findings.append(("Error", "", "The source package contains different article IDs. Separate the articles first."))
    return editions, next(iter(original_ids), "")


def import_receipts(repo):
    path = repo.path("registry", "imports.json")
    return read_mapping(path.read_text(encoding="utf-8")) if path.is_file() else {}


def inspect_import(repo, source, staged, *, mode="new", target="", corrections=None):
    if mode not in ("new", "preserve", "update"):
        raise ValueError("Choose an import mode.")
    findings = []
    existing_receipts = import_receipts(repo)
    proposed, source_id = mapped_editions(repo, source, corrections or {}, findings)
    # Stable across metadata corrections, IDs and reruns of the same imported input.
    source_fingerprint = digest([
        sorted((normalized_markdown(portable_markdown(data)[1]), name) for name, data in source.editions.items()),
        asset_fingerprints(source.assets),
    ])
    if source.origin:
        existing_receipts[source_fingerprint] = list(dict.fromkeys([
            *existing_receipts.get(source_fingerprint, []), *existing_receipts.get(source.origin, []),
        ]))
    reservations = repo.reservations()
    next_id = repo.next_id(reservations) if mode == "new" else ""
    article_id = {"new": next_id, "preserve": target or source_id, "update": target}[mode]
    valid_id = isinstance(article_id, str) and TOKEN.fullmatch(article_id)
    if not valid_id:
        findings.append(("Error", "", "Choose a valid existing ID, a concrete ID to preserve, or Import as new."))
    folder = repo.path("articles", article_id) if valid_id else None
    before = ""
    if mode == "update" and (not folder or not folder.is_dir()):
        findings.append(("Error", "", "Choose an existing article to update."))
    elif mode == "preserve" and valid_id and article_id.casefold() in repo.occupied_ids(reservations):
        findings.append(("Error", "", f"Article ID is already in use or reserved: {article_id}."))
    duplicates = match_duplicates(repo, proposed, source.assets, source_id, source_fingerprint, existing_receipts)
    if mode == "update" and valid_id and folder.is_dir():
        before = tree_fingerprint(folder)
        shutil.copytree(folder, staged, dirs_exist_ok=True)
    (staged / "assets").mkdir(parents=True, exist_ok=True)
    replaced_assets = set()
    added_assets = set()
    for name, data in source.assets.items():
        asset = staged / "assets" / name
        if not asset.exists():
            added_assets.add(name)
        elif asset.stat().st_size != len(data) or asset.read_bytes() != data:
            replaced_assets.add(name)
        asset.write_bytes(data)
    if replaced_assets:
        for path in sorted(staged.glob("*.md")):
            if path.stem not in proposed and replaced_assets.intersection(image_refs(load_article(path)[1])):
                findings.append(("Error", path.name, "An image replacement would change an edition outside this import. Use a new asset filename or include that edition."))

    canonical = {}
    for language, (original, body) in proposed.items():
        metadata = {**original, "id": article_id}
        file = staged / f"{language}.md"
        if source_id and valid_id and source_id != article_id:
            body = LINKS.sub(lambda m: m["destination"] + "../" + article_id if m["id"] == source_id else m[0], body)
        if mode == "update" and file.is_file():
            old, old_body = load_article(file)
            if old.get("title") and old.get("title") != metadata.get("title"):
                metadata.setdefault("legacy_title", old.get("legacy_title") or old["title"])
            for key in TRACKED | {"_kbforge_last_review"}:
                if key in old:
                    metadata[key] = old[key]
                else:
                    metadata.pop(key, None)
            if "translation_of" in old:
                metadata.setdefault("translation_of", old["translation_of"])
            if "review_on" in old and "review_on" not in metadata:
                metadata["review_on"] = old["review_on"]
            if ("source_revision" not in metadata and "source_revision" in old
                    and metadata.get("translation_of") == old.get("translation_of")):
                metadata["source_revision"] = old["source_revision"]
            changed_assets = replaced_assets | added_assets
            if metadata != old or body != old_body or (
                changed_assets and changed_assets.intersection(image_refs(body))
            ):
                record_article_edit(metadata, old_body)
            else:
                canonical[language] = old, old_body
                continue
        elif mode == "preserve":
            metadata.setdefault("status", "draft")
            metadata.setdefault("revision", 1)
            metadata.setdefault("updated_on", date.today().isoformat())
        else:
            for name in TRACKED - {"id"}:
                metadata.pop(name, None)
            metadata.update(status="draft", revision=1, updated_on=date.today().isoformat())
        if mode == "new":
            if metadata.get("translation_of"):
                if metadata.get("source_revision") not in (None, 1):
                    findings.append(("Warning", file.name, "Source revision was reset to 1. Review this translation against the imported source before publishing."))
                metadata["source_revision"] = 1
            for key in LIST_FIELDS:
                if isinstance(metadata.get(key), list) and all(isinstance(x, str) for x in metadata[key]):
                    metadata[key] = list(group_values(metadata, key, repo.category_aliases))
        if cover := metadata.get("cover_pdf"):
            if not isinstance(cover, str) or Path(cover).name != cover or Path(cover).suffix != ".pdf" or not repo.path("branding", cover).is_file():
                findings.append(("Error", file.name, "Install the referenced cover in collection branding or remove cover_pdf from this import."))
        canonical[language] = metadata, body
        save_article(file, metadata, body, raw_body=True)
    if valid_id and (not folder.exists() or mode == "update") and proposed:
        findings.extend(repo.validate(only_id=article_id, staged=staged,
                                      reservations_override={**reservations, article_id: ""}))
    if not proposed:
        findings.append(("Error", "", "Correct at least one edition before importing."))
    config_fingerprint = sha256(repo.path("kbforge.yaml").read_bytes()).hexdigest()
    signature = digest([mode, article_id, before, config_fingerprint, repo.config, canonical, asset_fingerprints(source.assets),
                        duplicates, source_fingerprint])
    return Plan(article_id, mode, findings, duplicates, canonical, signature, source_fingerprint, before,
                mode == "update" and bool(before) and tree_fingerprint(staged) == before)


STALE_ARTICLE = ("The saved article or its assets changed after this preview was generated. "
                 "No changes were applied. Refresh the preview and review the changes before confirming.")


def confirmation_record(path):
    return read_mapping(path.read_text(encoding="utf-8")) if path.is_file() else {}


def with_import_receipt(receipts, keys, article_id):
    return {**receipts, **{key: list(dict.fromkeys([*receipts.get(key, []), article_id]))
                          for key in keys if key}}


def import_owner(intent):
    token = intent.get("operation", "")
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ValueError("The DOCX confirmation record is invalid.")
    return "kbforge-docx:" + token


def owns_import_lock(repo, intent):
    lock = repo.path("registry", "allocate.lock")
    owner = import_owner(intent).encode("ascii")
    try:
        return (lock.is_file() and not filesystem_link(lock) and lock.stat().st_size == len(owner)
                and lock.read_bytes() == owner)
    except FileNotFoundError:
        return False


def import_lease(repo):
    return local_process_lock(repo.path("registry", ".docx-confirmation.lock"),
                              "A DOCX confirmation is still active. Try again when it finishes.")


def recover_import_confirmation(repo, confirmation):
    """Reconcile one confirmed write. Never apply a proposal from staging on recovery."""
    with import_lease(repo):
        intent = confirmation_record(confirmation)
        if not intent:
            return intent
        from .article_changes import require_clean

        require_clean(repo.path("registry"))
        if owns_import_lock(repo, intent):
            repo.path("registry", "allocate.lock").unlink()
        if intent["status"] == "checking":
            confirmation.unlink()
            return {}
        if intent["status"] == "committed":
            return intent
        with id_operation(repo, owner=import_owner(intent)):
            return recover_import_files(repo, confirmation, intent)


def recover_import_files(repo, confirmation, intent):
    if intent["status"] != "applying":
        raise ValueError("The DOCX confirmation record is invalid.")
    article_id = intent["article_id"]
    destination = repo.article_path(article_id, intent["language"]).parent
    name = intent["snapshot"]
    if name and not re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{8}", name):
        raise ValueError("The interrupted import snapshot record is invalid.")
    snapshot = repo.path("history", "imports", article_id, name) if name else None
    current = tree_fingerprint(destination)
    snapshot_exists = snapshot is not None and snapshot.exists()
    if current == intent["after"]:
        if snapshot and (not snapshot_exists or not (snapshot / ".revision.json").is_file()
                         or tree_fingerprint(snapshot, ignore_manifest=True) != intent["before"]):
            raise ValueError("The recovery snapshot could not be verified. Keep the batch and inspect article history.")
        if not snapshot:
            reservations = repo.reservations()
            if article_id not in reservations:
                write_json(repo.path("registry", "ids.yaml"), {**reservations, article_id: intent["reserved_on"]})
        path = repo.path("registry", "imports.json")
        write_json(path, with_import_receipt(import_receipts(repo), intent["source_keys"], article_id))
        intent["status"] = "committed"
        write_json(confirmation, intent)
        return intent
    if not current and snapshot_exists and tree_fingerprint(snapshot, ignore_manifest=True) == intent["before"]:
        (snapshot / ".revision.json").unlink(missing_ok=True)
        snapshot.rename(destination)
        current, snapshot_exists = intent["before"], False
    if current == intent["before"] and not snapshot_exists:
        confirmation.unlink()
        return {}
    raise ValueError("The article changed during the interrupted import. Keep the batch and review the saved article and recovery history.")


@contextmanager
def guard_import(repo, confirmation):
    if confirmation is None:
        yield ""
        return
    with import_lease(repo):
        if confirmation.exists():
            raise ValueError("Check the outcome of the previous confirmation in the DOCX batch.")
        intent = {"operation": uuid4().hex, "status": "checking"}
        write_json(confirmation, intent)
        try:
            yield intent["operation"]
        finally:
            if confirmation_record(confirmation).get("status") == "checking":
                confirmation.unlink()


def install_import(repo, source, *, expected=None, expected_destination=None, separate=False,
                   confirmation=None, verify_input=None, review_reason="", **options):
    """Revalidate inside the collection writer lock and roll back failed installations."""
    with (guard_import(repo, confirmation) as operation,
          id_operation(repo, owner="kbforge-docx:" + operation if operation else ""),
          collection_staging(repo.path("articles"), ".import-") as directory):
        staged = directory / "article"
        if verify_input:
            verify_input()
        plan = inspect_import(repo, source, staged, **options)
        if plan.mode == "update" and expected_destination is not None and plan.destination_fingerprint != expected_destination:
            raise ValueError(STALE_ARTICLE)
        if expected is not None and plan.signature != expected:
            raise ValueError("The collection or proposal changed after this preview was generated. "
                             "No changes were applied. Refresh the preview before confirming.")
        if not plan.permitted(separate):
            errors = [f"{path}: {message}" for level, path, message in plan.findings if level == "Error"]
            if errors:
                raise ValueError("Article package failed validation:\n" + "\n".join(errors))
            raise ValueError("Possible duplicate. Update an existing article or explicitly confirm a separate import.")
        destination = repo.path("articles", plan.article_id)
        registry = repo.path("registry", "ids.yaml")
        receipts_path = repo.path("registry", "imports.json")
        reservations = repo.reservations()
        receipts = import_receipts(repo)
        source_keys = [plan.source_fingerprint, source.origin]
        receipt = with_import_receipt(receipts, source_keys, plan.article_id)
        old_registry = registry.read_text(encoding="utf-8") if registry.exists() else None
        old_receipts = receipts_path.read_text(encoding="utf-8") if receipts_path.exists() else None
        snapshot = None
        if plan.mode == "update" and not plan.unchanged:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            snapshot = repo.path("history", "imports", plan.article_id, f"{stamp}-{uuid4().hex[:8]}")
        if confirmation is not None:
            intent = {"operation": operation, "status": "committed" if plan.unchanged else "applying", "article_id": plan.article_id,
                      "language": next(iter(plan.editions)), "before": plan.destination_fingerprint,
                      "after": tree_fingerprint(staged), "snapshot": snapshot.name if snapshot else "",
                      "source_keys": source_keys, "reserved_on": date.today().isoformat(), "signature": plan.signature}
            if review_reason:
                intent["separate_reason"] = review_reason
            write_json(confirmation, intent)
        if plan.unchanged:
            return plan
        registry_installed = receipts_installed = False
        try:
            if snapshot:
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                destination.rename(snapshot)
                # External editors do not use the collection lock. Check the
                # exact directory we are replacing before installing the import.
                if tree_fingerprint(snapshot) != plan.destination_fingerprint:
                    raise ValueError(STALE_ARTICLE)
                write_manifest(snapshot / ".revision.json", plan.article_id, "Before package update", kind="import")
            staged.rename(destination)
            if plan.mode != "update":
                write_json(registry, {**reservations, plan.article_id: date.today().isoformat()})
                registry_installed = True
            write_json(receipts_path, receipt)
            receipts_installed = True
        except BaseException:
            if receipts_installed:
                if old_receipts is None:
                    receipts_path.unlink()
                else:
                    atomic_text(receipts_path, old_receipts)
            if registry_installed:
                if old_registry is None:
                    registry.unlink()
                else:
                    atomic_text(registry, old_registry)
            if not staged.exists() and destination.exists():
                destination.rename(staged)
            if snapshot and snapshot.exists():
                (snapshot / ".revision.json").unlink(missing_ok=True)
                snapshot.rename(destination)
            if confirmation is not None:
                confirmation.unlink()
            raise
        if confirmation is not None:
            intent["status"] = "committed"
            write_json(confirmation, intent)
        return plan
