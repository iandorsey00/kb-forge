"""Migrate document IDs while preserving their historical reservations."""

from contextlib import ExitStack, contextmanager
from datetime import date
import os
from pathlib import Path
import re
from shutil import copy2
from tempfile import TemporaryDirectory

from .repository import TOKEN, read_mapping, save_article, validate_identifiers, write_json

# Match conventional Markdown destinations and reference definitions. Capture
# code separately so that URLs, prose, and examples retain their original text.
LINKS = re.compile(
    r"(?P<code>^[ \t]*([\x60~]{3,})[^\n]*\n[\s\S]*?(?:^[ \t]*\2[\x60~]*[ \t]*(?:\n|$)|\Z)|"
    r"(\x60+)[^\n]*?\3(?!\x60))|"
    r"(?P<destination>\]\([ \t]*<?|^[ \t]*\[[^\]\n]+\]:[ \t]*<?)"
    r"(?:\./)?\.\./(?P<id>" + TOKEN.pattern + r")(?=/)",
    re.MULTILINE,
)
SERIAL = re.compile(r"[-_]([0-9]+)$")


def edition_changes(editions, renames, *, remember_previous=True):
    targets = set(renames.values())
    remaining = set(renames)
    changes = {}

    def rewrite_link(match):
        new = renames.get(match["id"])
        return match["destination"] + "../" + new if new else match[0]

    for path, metadata, body, error in editions:
        if error or path.is_symlink() or path.parent.is_symlink():
            raise ValueError(
                f"Resolve the unreadable or linked article before renumbering: {path}"
            )
        old = path.parent.name
        article_id = metadata.get("id")
        new = renames.get(old)
        if new:
            if article_id != old:
                raise ValueError(f"Fix the source article ID before renumbering: {path}")
            previous = metadata.get("previous_ids", [])
            if not isinstance(previous, list) or not all(
                isinstance(value, str) for value in previous
            ):
                raise ValueError(f"Invalid previous_ids in {path}")
            metadata = {**metadata, "id": new}
            if remember_previous:
                metadata["previous_ids"] = list(dict.fromkeys([*previous, old]))
            remaining.discard(old)
        elif isinstance(article_id, str) and (article_id in renames or article_id in targets):
            raise ValueError(
                f"Resolve conflicting article metadata before renumbering: {path}"
            )

        related = metadata.get("related")
        references_changed = False
        if isinstance(related, list):
            updated = [
                renames.get(value, value) if isinstance(value, str) else value
                for value in related
            ]
            if updated != related:
                metadata = {**metadata, "related": updated}
                references_changed = True
        updated_body = LINKS.sub(rewrite_link, body)
        if new or references_changed or updated_body != body:
            changes[path] = metadata, updated_body
    if remaining:
        raise ValueError(f"No Markdown editions found for {', '.join(sorted(remaining))}.")
    return changes


def plan_renumber(repo, old, new, *, remember_previous=True):
    if (
        any(not TOKEN.fullmatch(value) for value in (old, new))
        or old.casefold() == new.casefold()
    ):
        raise ValueError("Specify two distinct, valid document IDs.")
    source = repo.path("articles", old)
    destination = repo.path("articles", new)
    registry = repo.path("registry", "ids.yaml")
    reserved = read_mapping(registry.read_text(encoding="utf-8"))
    if any(key.casefold() == new.casefold() for key in reserved) or any(
        item.name.casefold() == new.casefold() for item in source.parent.iterdir()
    ):
        raise ValueError(f"Destination ID is already in use or reserved: {new}")
    if not source.is_dir() or source.is_symlink():
        raise ValueError(
            f"Article directory does not exist or is a symbolic link: {old}"
        )
    if old not in reserved:
        raise ValueError(f"Register the source ID before renumbering: {old}")
    changes = edition_changes(
        repo.scan(), {old: new}, remember_previous=remember_previous
    )
    return source, destination, registry, reserved, changes


@contextmanager
def id_operation(repo, *, allow_recovery=False, owner=""):
    registry = repo.path("registry")
    registry.mkdir(exist_ok=True)
    with collection_write_lock(registry, allow_recovery=allow_recovery, owner=owner):
        yield


@contextmanager
def collection_write_lock(registry, *, allow_recovery=False, owner=""):
    from .article_changes import require_clean

    if not allow_recovery:
        require_clean(registry)
    lock = registry / "allocate.lock"
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise ValueError("Another collection write is active. Retry after it finishes.") from error
    try:
        with os.fdopen(descriptor, "wb") as stream:
            if owner:
                stream.write(owner.encode("ascii"))
        if not allow_recovery:
            require_clean(registry)
        yield
    finally:
        lock.unlink()


def apply_changes(moves, registry, reserved, changes, *, config_path=None, config=None):
    # Prepare replacements and preserve originals before moving any article.
    with TemporaryDirectory(dir=registry.parent, prefix=".renumber-") as directory:
        staging = Path(directory)
        replacements = {}
        for path, (metadata, body) in changes.items():
            staged = staging / f"{len(replacements)}.new"
            save_article(staged, metadata, body, raw_body=True)
            replacements[path] = staged
        if moves:
            staged = staging / "registry.new"
            today = date.today().isoformat()
            write_json(staged, {**reserved, **{path.name: today for path in moves.values()}})
            replacements[registry] = staged
        if config_path is not None:
            staged = staging / "config.new"
            write_json(staged, config)
            replacements[config_path] = staged
        originals = {}
        for path in replacements:
            original = staging / f"{len(originals)}.original"
            copy2(path, original)
            originals[path] = original

        moved = []
        installed = []
        try:
            for source, destination in moves.items():
                moved.append((source, destination))
                source.rename(destination)
            for path, staged in replacements.items():
                target = moves.get(path.parent, path.parent) / path.name
                installed.append((path, staged))
                os.replace(staged, target)
        except (OSError, ValueError, KeyboardInterrupt):
            for source, destination in reversed(moved):
                if not source.exists() and destination.exists():
                    destination.rename(source)
            for path, staged in reversed(installed):
                if not staged.exists():
                    os.replace(originals[path], path)
            raise


def renumber(repo, old, new, *, force=False, remember_previous=True):
    if not force:
        return list(plan_renumber(repo, old, new, remember_previous=remember_previous)[-1])
    with id_operation(repo):
        source, destination, registry, reserved, changes = plan_renumber(
            repo, old, new, remember_previous=remember_previous
        )
        if remember_previous:
            with renumber_recovery(repo, changes):
                apply_changes({source: destination}, registry, reserved, changes)
        else:
            apply_changes({source: destination}, registry, reserved, changes)
        return list(changes)


def plan_renumber_all(repo, identifiers):
    registry = repo.path("registry", "ids.yaml")
    reserved = read_mapping(registry.read_text(encoding="utf-8"))
    occupied = {name.casefold() for name in reserved}
    occupied.update(path.name.casefold() for path in repo.path("articles").iterdir())
    editions = list(repo.scan())
    names = sorted({path.parent.name for path, _, _, _ in editions})
    renames = {}
    destinations = {}
    prefix = identifiers["prefix"] + identifiers["separator"]
    digits = identifiers["digits"]
    for old in names:
        if not TOKEN.fullmatch(old) or old not in reserved:
            raise ValueError(f"Register a valid source ID before renumbering: {old}")
        suffix = SERIAL.search(old)
        if not suffix:
            raise ValueError(f"{old} has no numeric suffix. Renumber it individually first.")
        number = int(suffix[1])
        if number >= 10 ** digits:
            raise ValueError(f"{old} does not fit in {digits} digits. Choose a larger width.")
        new = f"{prefix}{number:0{digits}d}"
        if new == old:
            continue
        key = new.casefold()
        if key in destinations:
            raise ValueError(f"{old} and {destinations[key]} would both become {new}.")
        if key in occupied:
            raise ValueError(f"Destination ID is already in use or reserved: {new}")
        renames[old] = new
        destinations[key] = old
    return renames, registry, reserved, edition_changes(editions, renames)


def identifier_format(current, prefix, digits, separator):
    updated = {**current, "prefix": prefix, "digits": digits}
    if separator is not None:
        updated["separator"] = separator
    validate_identifiers(updated)
    return updated


@contextmanager
def renumber_recovery(repo, changes):
    from .history import snapshot

    with ExitStack() as recovery:
        for article_id in sorted({path.parent.name for path in changes}):
            recovery.enter_context(snapshot(repo, article_id, "Before changing article identifiers or references", kind="lifecycle"))
        yield


def renumber_all(repo, prefix, digits, *, separator=None, force=False):
    if not force:
        identifiers = identifier_format(repo.config["identifiers"], prefix, digits, separator)
        return plan_renumber_all(repo, identifiers)[0]
    with id_operation(repo):
        config_file = repo.path("kbforge.yaml")
        config = read_mapping(config_file.read_text(encoding="utf-8"))
        current = config["identifiers"]
        identifiers = identifier_format(current, prefix, digits, separator)
        renames, registry, reserved, changes = plan_renumber_all(repo, identifiers)
        moves = {
            repo.path("articles", old): repo.path("articles", new)
            for old, new in renames.items()
        }
        config_path = config_file if identifiers != current else None
        config["identifiers"] = identifiers
        if moves or config_path is not None:
            with renumber_recovery(repo, changes):
                apply_changes(
                    moves, registry, reserved, changes, config_path=config_path, config=config
                )
        repo.config = config
        return renames
