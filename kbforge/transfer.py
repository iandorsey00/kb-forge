"""Preview and install an additive transfer of complete draft article groups."""

import argparse
from contextlib import contextmanager
from datetime import date
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import shutil
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_IFDIR, S_IFMT, S_IFREG
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from .article_changes import (JOURNAL, TRANSFER_ID as TRANSFER_RECEIPT, file_hash, install_article_files,
                              recover_article_update, require_clean)
from .importing import (MAX_MARKDOWN, asset_bytes, check_name, digest, filesystem_link, portable_markdown)
from .local_settings import local_process_lock
from .presentation import MAX_ORIGINAL_PDF, PDF_ASSET, validate_original_file
from .renumber import LINKS, id_operation
from .repository import ARTICLE_ASSET, BUILTIN_FIELDS, LANGUAGE, TOKEN, Repository, article_source, read_mapping, write_json
from .svg import MAX_IMAGE_BYTES

MANIFEST = "transfer.json"
LEGACY_METADATA = "KBForge-Transfer.json"
FORMAT = "kbforge-draft-transfer"
OWNER = "kbforge-transfer:"
SHA256 = re.compile(r"[0-9a-f]{64}")
MAX_ENTRIES = 12000
MAX_ARCHIVE = 2 * 1024**3
MAX_MANIFEST = 4 * 1024**2


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def path_info(name):
    parts = name.split("/")
    for part in parts:
        check_name(part)
    if name == MANIFEST:
        return MAX_MANIFEST
    if len(parts) < 3 or parts[0] != "markdown" or not TOKEN.fullmatch(parts[1]):
        raise ValueError(f"Unexpected transfer entry: {name}.")
    if len(parts) == 3 and parts[2].endswith(".md") and LANGUAGE.fullmatch(parts[2][:-3]):
        return MAX_MARKDOWN
    if len(parts) == 4 and parts[2] == "assets" and ARTICLE_ASSET.fullmatch(parts[3]):
        return MAX_ORIGINAL_PDF if PDF_ASSET.fullmatch(parts[3]) else MAX_IMAGE_BYTES
    raise ValueError(f"Unexpected transfer entry: {name}.")


def archive_hash(path):
    if not path.is_file() or filesystem_link(path) or path.stat().st_size > MAX_ARCHIVE:
        raise ValueError("Choose an unlinked transfer ZIP up to 2 GiB.")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def draft_inputs(repo, selection):
    paths, metadata, templates, folders = {}, {}, {}, set()
    for path, details, _, error in repo.scan():
        key = path.parent.name
        if selection and key not in selection:
            continue
        # Implicit selection picks current draft groups. Explicit selection checks every edition.
        if error:
            raise ValueError(f"Resolve the unreadable article before transfer: {key}.")
        if details.get("status") != "draft" and not selection:
            continue
        if details.get("status") != "draft":
            raise ValueError(f"Transfer export requires a draft edition: {key}/{path.name}.")
        if details.get("id") != key or details.get("language") != path.stem:
            raise ValueError(f"Correct the source article ID and language before transfer: {key}/{path.name}.")
        if filesystem_link(path) or filesystem_link(path.parent):
            raise ValueError(f"Transfer requires unlinked article files: {key}/{path.name}.")
        kind = details.get("type")
        if not isinstance(kind, str) or kind not in repo.templates:
            raise ValueError(f"Configure the source document type for {key}.")
        templates[kind] = repo.templates[kind]
        folder = repo.path("articles", key, "assets")
        if key not in folders and folder.exists():
            if not folder.is_dir() or filesystem_link(folder):
                raise ValueError(f"Transfer requires an unlinked asset folder: {key}.")
            for asset in sorted(folder.iterdir()):
                if not asset.is_file() or filesystem_link(asset):
                    raise ValueError(f"Transfer requires regular article assets: {key}/{asset.name}.")
                paths[f"markdown/{key}/assets/{asset.name}"] = asset
        folders.add(key)
        name = f"markdown/{key}/{path.name}"
        paths[name] = path
        metadata[name] = details
    if not paths or selection and folders != selection:
        raise ValueError("Choose existing draft articles for transfer.")
    # Never silently omit other language editions in a selected article.
    for key in folders:
        names = {f"markdown/{key}/{path.name}" for path in repo.path("articles", key).glob("*.md")}
        if not names <= metadata.keys():
            raise ValueError(f"Transfer requires all editions of {key} to be drafts.")
    fields = {key: definition for key, definition in repo.custom_fields.items()
              if any(key in details for details in metadata.values())}
    return paths, templates, fields


def write_archive(repo, destination, selection):
    if destination.resolve().is_relative_to(repo.root):
        raise ValueError("Save the private transfer ZIP outside the collection.")
    # Select and read under the native source lock so versions stay consistent.
    with id_operation(repo):
        paths, templates, fields = draft_inputs(repo, selection)
        covers = {}
        from .pdf import theme_asset

        for name, file in paths.items():
            if not name.endswith(".md"):
                continue
            metadata, _ = portable_markdown(file.read_bytes())
            if cover := metadata.get("cover_pdf"):
                asset = theme_asset(repo, cover, {".pdf"})
                covers[cover] = file_hash(asset)
        if len(paths) + 1 > MAX_ENTRIES:
            raise ValueError("This transfer exceeds the entry limit. Split it into smaller batches.")
        with destination.open("xb") as output:
            try:
                hashes, folded, total = {}, set(), 0
                with ZipFile(output, "w", compression=ZIP_DEFLATED, allowZip64=True) as archive:
                    for name, source in sorted(paths.items()):
                        limit = path_info(name)
                        size = source.stat().st_size
                        if not 0 < size <= limit or name.casefold() in folded:
                            raise ValueError(f"Transfer entry is empty, too large or colliding: {name}.")
                        folded.add(name.casefold())
                        total += size
                        if total > MAX_ARCHIVE - MAX_MANIFEST:
                            raise ValueError("The expanded transfer exceeds the 2 GiB limit.")
                        with source.open("rb") as stream, archive.open(name, "w") as entry:
                            checksum = sha256()
                            remaining = size
                            while remaining:
                                block = stream.read(min(remaining, 1024 * 1024))
                                if not block:
                                    raise ValueError(f"Source changed while exporting: {name}.")
                                checksum.update(block)
                                entry.write(block)
                                remaining -= len(block)
                            if stream.read(1):
                                raise ValueError(f"Source changed while exporting: {name}.")
                        if file_hash(source) != checksum.hexdigest():
                            raise ValueError(f"Source changed while exporting: {name}.")
                        hashes[name] = checksum.hexdigest()
                    manifest = json_bytes({"format": FORMAT, "version": 1, "files": hashes,
                                           "templates": templates, "metadata_fields": fields, "cover_hashes": covers})
                    if len(manifest) > MAX_MANIFEST:
                        raise ValueError("The transfer manifest is too large.")
                    archive.writestr(MANIFEST, manifest)
            except BaseException:
                output.close()
                destination.unlink()
                raise
    return {"archive_sha256": archive_hash(destination),
            "articles": len({name.split("/")[1] for name in paths}),
            "editions": sum(name.endswith(".md") for name in paths)}


def legacy_wrapper(files):
    root = files[0].filename.partition("/")[0]
    if root in ("markdown", "branding", "pdf", MANIFEST):
        return ""
    check_name(root)
    if any(not item.filename.startswith(root + "/") for item in files):
        return ""
    return root + "/"


def legacy_artifact(name):
    parts = name.split("/")
    if len(parts) == 2 and parts[0] == "branding" and parts[1].endswith(".pdf"):
        return True
    return (len(parts) == 3 and parts[0] == "pdf" and TOKEN.fullmatch(parts[1])
            and parts[2].endswith(".pdf") and LANGUAGE.fullmatch(parts[2][:-4]))


def legacy_directory(name):
    parts = name.rstrip("/").split("/")
    return (parts[0] in ("markdown", "pdf") and (
        len(parts) == 1 or len(parts) == 2 and TOKEN.fullmatch(parts[1])
        or len(parts) == 3 and parts[0] == "markdown" and TOKEN.fullmatch(parts[1]) and parts[2] == "assets"
    )) or parts == ["branding"]


def read_archive(path, stage, *, legacy_digest=""):
    fingerprint = archive_hash(path)
    if legacy_digest and fingerprint != legacy_digest:
        raise ValueError("The legacy archive SHA-256 differs from the verified digest.")
    hashes, entries, spellings, covers = {}, {}, {}, {}
    try:
        with ZipFile(path) as archive:
            files = archive.infolist()
            if not 1 <= len(files) <= MAX_ENTRIES:
                raise ValueError("The transfer has an invalid entry count.")
            wrapper = legacy_wrapper(files) if legacy_digest else ""
            allow_legacy_metadata = bool(legacy_digest) and not any(
                item.filename.removeprefix(wrapper) == MANIFEST for item in files
            )
            total = 0
            for item in files:
                name = item.filename.removeprefix(wrapper)
                if (item.orig_filename != item.filename or item.flag_bits & 1
                        or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                        or item.external_attr & FILE_ATTRIBUTE_REPARSE_POINT):
                    raise ValueError("The transfer has an unsupported or linked ZIP entry.")
                if item.is_dir():
                    if (item.file_size or S_IFMT(item.external_attr >> 16) not in (0, S_IFDIR)
                            or not legacy_digest or (name and not legacy_directory(name))):
                        raise ValueError("The transfer has an unexpected directory entry.")
                    if name:
                        for part in name.rstrip("/").split("/"):
                            check_name(part)
                    continue
                if S_IFMT(item.external_attr >> 16) not in (0, S_IFREG):
                    raise ValueError("The transfer has an unsupported or linked ZIP entry.")
                parts = name.split("/")
                for part in parts:
                    check_name(part)
                for index in range(1, len(parts) + 1):
                    prefix = "/".join(parts[:index])
                    if spellings.setdefault(prefix.casefold(), prefix) != prefix:
                        raise ValueError(f"Case-insensitive transfer collision: {name}.")
                artifact = bool(legacy_digest and legacy_artifact(name))
                if allow_legacy_metadata and name == LEGACY_METADATA:
                    limit = MAX_MANIFEST
                else:
                    limit = MAX_ORIGINAL_PDF if artifact else path_info(name)
                total += item.file_size
                if name in entries or not 0 < item.file_size <= limit or total > MAX_ARCHIVE:
                    raise ValueError(f"Duplicate, empty or oversized transfer entry: {name}.")
                output = stage.joinpath(*parts)
                output.parent.mkdir(parents=True, exist_ok=True)
                checksum = sha256()
                with archive.open(item) as source, output.open("xb") as target:
                    remaining = item.file_size
                    while remaining:
                        block = source.read(min(remaining, 1024 * 1024))
                        if not block:
                            raise ValueError(f"Transfer entry has an incorrect size: {name}.")
                        remaining -= len(block)
                        target.write(block)
                        checksum.update(block)
                    if source.read(1):
                        raise ValueError(f"Transfer entry has an incorrect size: {name}.")
                hashes[name] = checksum.hexdigest()
                entries[name] = output
                if artifact:
                    validate_original_file(output)
                    if parts[0] == "branding":
                        covers[parts[1]] = hashes[name]
    except (BadZipFile, RuntimeError, NotImplementedError, EOFError) as error:
        raise ValueError("The transfer ZIP could not be verified.") from error
    if archive_hash(path) != fingerprint:
        raise ValueError("The transfer ZIP changed during verification.")
    manifest_path = entries.pop(MANIFEST, None)
    hashes.pop(MANIFEST, None)
    if manifest_path is None:
        if not legacy_digest:
            raise ValueError("Transfer manifest missing. A legacy Markdown ZIP requires its independently verified SHA-256.")
        manifest = {}
        entries.pop(LEGACY_METADATA, None)
        entries = {name: item for name, item in entries.items() if not legacy_artifact(name)}
    else:
        manifest = read_mapping(manifest_path.read_text(encoding="utf-8"))
        if (manifest.get("format") != FORMAT or type(manifest.get("version")) is not int or manifest["version"] != 1
                or manifest.get("files") != hashes or not isinstance(manifest.get("templates"), dict)
                or not isinstance(manifest.get("metadata_fields"), dict)
                or not isinstance(manifest.get("cover_hashes", {}), dict)):
            raise ValueError("Transfer manifest version or file digests do not match the package.")
        covers = manifest.get("cover_hashes", {})
    return fingerprint, entries, manifest, covers


def historical_ids(repo):
    occupied = {path.name for folder in ("history/imports", "history/revisions", "trash")
                for path in repo.path(*folder.split("/")).glob("*") if TOKEN.fullmatch(path.name)}
    versions = []
    for path, metadata, _, error in repo.scan():
        if error:
            raise ValueError(f"Resolve the unreadable destination edition first: {path.parent.name}/{path.name}.")
        aliases = metadata.get("previous_ids", [])
        if not isinstance(aliases, list) or not all(isinstance(key, str) and TOKEN.fullmatch(key) for key in aliases):
            raise ValueError(f"Correct the historical IDs for {path.parent.name}.")
        occupied.update(aliases)
        versions.append((path.relative_to(repo.root).as_posix(), file_hash(path)))
    return occupied, versions


def allocate(repo, ids, reserved, occupied):
    config = repo.config["identifiers"]
    prefix = config["prefix"] + config["separator"]
    width = config["digits"]
    mask = re.compile(rf"{re.escape(prefix)}([0-9]+)", re.I)
    highest = max((int(match[1]) for key in occupied | set(reserved) if (match := mask.fullmatch(key))),
                  default=config["start"] - 1)
    start = max(config["start"], highest + 1)
    if start + len(ids) > 10**width:
        raise ValueError("The destination ID range cannot hold this batch.")
    return {old: f"{prefix}{number:0{width}d}" for number, old in enumerate(sorted(ids), start)}


def template_capabilities(template):
    mode = template.get("presentation", "article")
    return (template.get("sections"), mode, template.get("pdf_cover", mode != "compact"),
            template.get("pdf_toc", mode != "compact"), template.get("html_toc", mode == "article"),
            template.get("replace_static_contents", False))


def plan_transfer(repo, archive, scratch, legacy_digest=""):
    archive_sha, entries, manifest, covers = read_archive(archive, scratch, legacy_digest=legacy_digest)
    for receipt in repo.path("registry", "transfer-receipts").glob("*.json"):
        if not TRANSFER_RECEIPT.fullmatch(receipt.name) or filesystem_link(receipt):
            continue
        saved = read_mapping(receipt.read_text(encoding="utf-8"))
        if saved.get("status") == "committed" and saved.get("plan", {}).get("archive_sha256") == archive_sha:
            raise ValueError("This archive already has a committed receipt. Use the original reviewed plan.")
    editions, assets = {}, {}
    for name, path in entries.items():
        parts = name.split("/")
        if len(parts) == 3:
            editions.setdefault(parts[1], {})[parts[2]] = portable_markdown(path.read_bytes())
        else:
            asset = parts[3]
            if PDF_ASSET.fullmatch(asset):
                validate_original_file(path)
            else:
                asset_bytes(asset, path.read_bytes())
            assets.setdefault(parts[1], {})[asset] = path
    if not editions or assets.keys() - editions.keys() or len(editions) != len({key.casefold() for key in editions}):
        raise ValueError("The package must contain distinct articles and at least one edition per asset folder.")

    registry = repo.path("registry", "ids.yaml")
    before = file_hash(registry)
    reserved = repo.reservations()
    historic, versions = historical_ids(repo)
    occupied = repo.occupied_ids(reserved) | historic
    mapping = allocate(repo, editions, reserved, occupied)
    aliases = {key.casefold(): None for key in occupied}
    aliases.update({new.casefold(): None for new in mapping.values()})
    # Source identities are retained separately from routing aliases.
    aliases.update({old.casefold(): None for old in mapping})
    staged, updates, incoming = {}, {}, set()
    for old, new in mapping.items():
        folder = scratch / "mapped" / new
        folder.mkdir(parents=True)
        staged[new] = folder
        for name, (metadata, body) in sorted(editions[old].items()):
            label = f"{old}/{name}"
            kind = metadata.get("type")
            if metadata.get("id") != old or metadata.get("language") != name[:-3] or metadata.get("status") != "draft":
                raise ValueError(f"Transfer needs a matching ID, language and draft status: {label}.")
            if name[:-3] not in repo.config["languages"]:
                raise ValueError(f"Enable the destination language before transfer: {name[:-3]}.")
            if not isinstance(kind, str) or kind not in repo.templates:
                raise ValueError(f"Configure the destination document type for {label}: {kind}.")
            if manifest:
                source_type = manifest["templates"].get(kind)
                if not isinstance(source_type, dict) or template_capabilities(source_type) != template_capabilities(repo.templates[kind]):
                    raise ValueError(f"Destination template capabilities differ for {kind}.")
            for field in metadata.keys() - BUILTIN_FIELDS:
                if field not in repo.custom_fields:
                    raise ValueError(f"Configure the destination metadata field {field} for {label}.")
                if manifest:
                    definition = manifest["metadata_fields"].get(field)
                    if not isinstance(definition, dict) or definition.get("type") != repo.custom_fields[field]["type"]:
                        raise ValueError(f"Destination metadata type differs for {field}.")
            if metadata.get("cover_pdf"):
                from .pdf import theme_asset

                name = metadata["cover_pdf"]
                cover = theme_asset(repo, name, {".pdf"})
                if (manifest or name in covers) and file_hash(cover) != covers.get(name):
                    raise ValueError(f"The destination cover PDF differs from the transfer: {name}.")
            previous = metadata.get("previous_ids", [])
            if not isinstance(previous, list):
                raise ValueError(f"Invalid historical IDs in {label}.")
            for alias in previous:
                if not isinstance(alias, str) or not TOKEN.fullmatch(alias) or aliases.setdefault(alias.casefold(), old) != old:
                    raise ValueError(f"Conflicting historical ID in {label}.")
            options = {**metadata, "id": new}
            options.setdefault("source_id", old)
            if isinstance(options.get("related"), list):
                options["related"] = [mapping.get(key, key) if isinstance(key, str) else key for key in options["related"]]
            body = LINKS.sub(lambda match: (match["destination"] + "../" + mapping[match["id"]]
                                            if match["id"] in mapping else match[0]), body)
            file = folder / name
            file.write_text(article_source(options, body, raw_body=True), encoding="utf-8")
            destination = repo.article_path(new, name[:-3])
            updates[destination] = file
            incoming.add(destination)
        for name, source in assets.get(old, {}).items():
            file = folder / "assets" / name
            file.parent.mkdir(exist_ok=True)
            shutil.move(source, file)
            updates[repo.path("articles", new, "assets", name)] = file
    reservations = {**reserved, **dict.fromkeys(mapping.values(), date.today().isoformat())}
    findings = repo.validate(only_paths=incoming, staged_articles=staged, reservations_override=reservations)
    if any(level == "Error" for level, _, _ in findings):
        raise ValueError("Transfer validation failed:\n" + "\n".join(
            f"{path}: {message}" for kind, path, message in findings if kind == "Error"
        ))
    plan = {"format": FORMAT, "version": 1, "archive_sha256": archive_sha,
            "destination": digest(str(repo.root)), "id_strategy": "append-sequential", "id_map": mapping,
            "articles": len(mapping), "editions": len(incoming), "findings": findings,
            "destination_state": digest([file_hash(repo.path("kbforge.yaml")), before, sorted(occupied), versions])}
    plan["approval"] = digest(plan)
    plan["findings"] = [list(finding) for finding in findings]
    return plan, updates, reservations, before


@contextmanager
def transfer_lease(repo):
    registry = repo.path("registry")
    registry.mkdir(exist_ok=True)
    with local_process_lock(registry / ".transfer-operation.lock", "Another transfer is still active."):
        yield


def load_approval(path):
    plan = read_mapping(path.read_text(encoding="utf-8"))
    approval = plan.pop("approval", None)
    if (not isinstance(approval, str) or not SHA256.fullmatch(approval) or digest(plan) != approval
            or plan.get("format") != FORMAT or plan.get("version") != 1):
        raise ValueError("The reviewed transfer plan is invalid or was edited.")
    return {**plan, "approval": approval}


def receipt_path(repo, approval):
    return repo.path("registry", "transfer-receipts", approval + ".json")


def apply_transfer(repo, archive, reviewed, *, legacy_digest=""):
    approval = reviewed["approval"]
    if not SHA256.fullmatch(approval) or reviewed["destination"] != digest(str(repo.root)):
        raise ValueError("Create and review a plan for this exact destination collection.")
    if archive_hash(archive) != reviewed["archive_sha256"]:
        raise ValueError("The transfer ZIP changed after review.")
    receipt = receipt_path(repo, approval)
    owner = OWNER + approval
    with transfer_lease(repo):
        require_clean(repo.path("registry"))
        if receipt.is_file() and not filesystem_link(receipt):
            committed = read_mapping(receipt.read_text(encoding="utf-8"))
            if committed.get("plan") != reviewed:
                raise ValueError("The saved transfer receipt differs from the reviewed plan.")
            return committed
        with id_operation(repo, owner=owner), TemporaryDirectory(prefix="kbforge-transfer-") as directory:
            plan, updates, reservations, before = plan_transfer(Repository(repo.root), archive, Path(directory), legacy_digest)
            if plan != reviewed:
                raise ValueError("The destination or transfer changed after preview. Create a fresh plan for review.")
            registry = repo.path("registry", "ids.yaml")
            committed = {"status": "committed", "applied_on": date.today().isoformat(), "plan": plan}
            expected = {path: None for path in updates}
            expected.update({registry: before, receipt: None})
            install_article_files(repo, {registry: json_bytes(reservations), **updates, receipt: json_bytes(committed)},
                                  expected=expected, owner=owner)
    return committed


def recover_transfer(repo, reviewed):
    approval = reviewed["approval"]
    if not SHA256.fullmatch(approval) or reviewed["destination"] != digest(str(repo.root)):
        raise ValueError("Use the reviewed plan belonging to this destination.")
    owner = OWNER + approval
    registry = repo.path("registry")
    with transfer_lease(repo):
        journal = registry / JOURNAL
        if journal.exists():
            if filesystem_link(journal) or not journal.is_dir():
                raise ValueError("Use the original, unlinked recovery directory.")
            state = read_mapping((journal / "changes.json").read_text(encoding="utf-8"))
            if state.get("owner") != owner:
                raise ValueError("The pending article recovery belongs to a different operation.")
        lock = registry / "allocate.lock"
        if lock.exists():
            if (filesystem_link(lock) or lock.stat().st_size != len(owner)
                    or lock.read_bytes() != owner.encode("ascii")):
                raise ValueError("A different collection writer owns the lock.")
            lock.unlink()
        return recover_article_update(repo)


def save_preview(repo, archive, destination, legacy_digest=""):
    if destination.resolve().is_relative_to(repo.root):
        raise ValueError("Save the private plan outside the collection.")
    with id_operation(repo), TemporaryDirectory(prefix="kbforge-transfer-") as directory:
        plan, _, _, _ = plan_transfer(Repository(repo.root), archive, Path(directory), legacy_digest)
    with destination.open("xb") as stream:
        stream.write(json_bytes(plan))
    return plan


def main(argv):
    parser = argparse.ArgumentParser(prog="python -m kbforge transfer",
                                     description="Move reviewed draft articles to a compatible collection.")
    parser.add_argument("collection", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    export = actions.add_parser("export", help="Export a verified draft-only Markdown ZIP")
    export.add_argument("archive", type=Path)
    export.add_argument("--article", action="append", default=[], help="Repeat to select complete draft articles")
    preview = actions.add_parser("preview", help="Validate the full batch and write its private ID plan")
    apply = actions.add_parser("apply", help="Apply the exact reviewed additive plan")
    for action in (preview, apply):
        action.add_argument("archive", type=Path)
        action.add_argument("plan", type=Path)
        action.add_argument("--legacy-sha256", default="", help="Require a trusted digest for a legacy Markdown ZIP")
    apply.add_argument("--approve", required=True, help="Approval digest from the reviewed plan")
    recovery = actions.add_parser("recover", help="Roll back an interrupted transfer with the workspace stopped")
    recovery.add_argument("plan", type=Path)
    args = parser.parse_args(argv)
    try:
        repo = Repository(args.collection)
        if args.action == "export":
            result = write_archive(repo, args.archive, set(args.article))
        elif args.action == "recover":
            result = {"rolled_back": recover_transfer(repo, load_approval(args.plan))}
        else:
            legacy = args.legacy_sha256.lower()
            if legacy and not SHA256.fullmatch(legacy):
                raise ValueError("Use a 64-character verified SHA-256 digest.")
            if args.action == "preview":
                result = save_preview(repo, args.archive, args.plan, legacy)
            else:
                reviewed = load_approval(args.plan)
                if args.approve != reviewed["approval"]:
                    raise ValueError("Approve the exact digest displayed in the reviewed plan.")
                result = apply_transfer(repo, args.archive, reviewed, legacy_digest=legacy)
        print(json.dumps(result, indent=2, ensure_ascii=True))
    except (ValueError, OSError, KeyError) as error:
        print(f"KB Forge: {error}", file=sys.stderr)
        return 1
    return 0
