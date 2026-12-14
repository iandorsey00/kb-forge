"""Inspect and restore a complete collection backup without replacing a collection."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
import re
from shutil import copyfileobj, rmtree
from stat import S_IFDIR, S_IFMT, S_IFREG
from tempfile import TemporaryDirectory
from unicodedata import normalize
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from .article_changes import require_clean
from .collection_manager import outside_checkout
from .repository import Repository, read_mapping

MAX_MEMBERS = 100_000
MAX_RESTORED_BYTES = 16 * 1024**3
DEVICE_NAME = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.IGNORECASE)


@dataclass(frozen=True)
class RestorePreview:
    name: str
    files: int
    expanded_size: int
    fingerprint: str
    folder: str


def restore_folder_name(value):
    if (not value or value in (".", "..") or value.endswith((".", " "))
            or DEVICE_NAME.match(value) or re.search(r'[/\\:<>|?"*\x00-\x1f]', value)):
        raise ValueError("Enter a single new folder name using characters supported on Windows, macOS, and Linux.")
    return value


def destination_path(destination):
    if destination.exists() or destination.is_symlink():
        raise ValueError("Restore to a new folder. The destination already exists.")
    destination = outside_checkout(destination)
    if not destination.parent.is_dir():
        raise ValueError("Choose an existing parent for the new collection.")
    if any((parent / "kbforge.yaml").is_file() for parent in destination.parents):
        raise ValueError("Restore to a new folder outside existing collections.")
    return destination


@contextmanager
def checked_backup(source):
    if not source.is_file() or source.is_symlink():
        raise ValueError("Choose an existing collection backup ZIP.")
    try:
        with source.open("rb") as stream:
            fingerprint = file_digest(stream, "sha256").hexdigest()
            stream.seek(0)
            with ZipFile(stream) as archive:
                seen, parents, roots, files, spellings = set(), set(), set(), {}, {}
                total = 0
                for member in archive.infolist():
                    parts = member.filename.removesuffix("/").split("/")
                    mode = S_IFMT(member.external_attr >> 16)
                    safe_mode = (0, S_IFDIR) if member.is_dir() else (0, S_IFREG)
                    if (member.orig_filename != member.filename or mode not in safe_mode
                            or member.external_attr & 0x400 or member.flag_bits & 1
                            or member.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                            or any(not part or part in (".", "..") or part.endswith((".", " "))
                                   or DEVICE_NAME.match(part)
                                   or re.search(r'[\\:<>|?"*\x00-\x1f]', part) for part in parts)):
                        raise ValueError("The ZIP contains an unsafe file or linked directory.")
                    key = tuple(normalize("NFC", part).casefold() for part in parts)
                    if key in seen:
                        raise ValueError("The ZIP contains conflicting file names.")
                    seen.add(key)
                    roots.add(parts[0])
                    for size in range(1, len(key) + 1):
                        spelling = tuple(parts[:size])
                        if spellings.setdefault(key[:size], spelling) != spelling:
                            raise ValueError("The ZIP contains conflicting directory or file names.")
                        if size < len(key):
                            parents.add(key[:size])
                    if not member.is_dir():
                        files[tuple(parts)] = member
                        total += member.file_size
                    if len(seen) > MAX_MEMBERS or total > MAX_RESTORED_BYTES:
                        raise ValueError("The backup exceeds the supported size or file count.")
                if len(roots) != 1 or any(
                    tuple(normalize("NFC", part).casefold() for part in parts) in parents for parts in files
                ):
                    raise ValueError("Choose a backup of exactly one collection, with no conflicting paths.")
                config_entry = files.get((next(iter(roots)), "kbforge.yaml"))
                if config_entry is None or config_entry.file_size > 2 * 1024 * 1024:
                    raise ValueError("The backup is missing a supported collection configuration.")
                config = read_mapping(archive.read(config_entry).decode("utf-8"))
                name = config.get("branding", {}).get("name")
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("The backup is missing the collection name.")
                yield RestorePreview(name, len(files), total, fingerprint, next(iter(roots))), archive
    except (BadZipFile, NotImplementedError, RuntimeError, TypeError, UnicodeError, AttributeError) as error:
        raise ValueError("The collection backup could not be read or verified.") from error


def preview_restore(source, destination):
    destination_path(destination)
    with checked_backup(source) as (preview, _):
        return preview


def restore_collection(source, destination, expected):
    destination = destination_path(destination)
    with checked_backup(source) as (preview, archive):
        if preview.fingerprint != expected:
            raise ValueError("The backup changed after preview. Preview it again before restoring.")
        with TemporaryDirectory(prefix=".kbforge-restore-", dir=destination.parent) as directory:
            staging = Path(directory)
            for member in archive.infolist():
                parts = member.filename.removesuffix("/").split("/")[1:]
                target = staging.joinpath(*parts)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as data, target.open("xb") as output:
                        copyfileobj(data, output)
            staged = Repository(staging)
            staged.reservations()
            require_clean(staged.path("registry"))
            try:
                destination.mkdir()  # Claim the name without replacing an existing directory.
            except FileExistsError:
                raise ValueError("Restore to a new folder. The destination already exists.") from None
            try:
                # Publish the configuration last so partial folders cannot be opened as collections.
                for item in staging.iterdir():
                    if item.name != "kbforge.yaml":
                        item.rename(destination / item.name)
                (staging / "kbforge.yaml").rename(destination / "kbforge.yaml")
            except BaseException:
                rmtree(destination)
                raise
    return destination
