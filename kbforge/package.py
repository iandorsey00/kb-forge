"""Import and export Markdown editions and their article-local assets."""

from datetime import date
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from .pdf import export_pdf, pdf_available, theme_asset
from .repository import ASSET, IMAGE_TYPES, TOKEN, load_article, read_mapping, write_json
from .svg import MAX_IMAGE_BYTES


def import_package(repo, source):
    """Import into an unused ID while retaining the source folder."""
    source = Path(source)
    if not source.is_dir() or source.is_symlink():
        raise ValueError("Select an article package directory.")
    articles = repo.path("articles")
    articles.mkdir(exist_ok=True)
    registry = repo.path("registry", "ids.yaml")
    lock = repo.path("registry", "allocate.lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise ValueError("Another ID operation is active.") from error
    try:
        os.close(fd)
        # Copy and inspect a snapshot before putting it in the collection.
        with TemporaryDirectory(dir=repo.root, prefix=".import-") as temporary:
            staged = Path(temporary) / "package"
            staged.mkdir()
            article_id = copy_package(repo, source, staged)
            destination = repo.path("articles", article_id)
            reservations = read_mapping(registry.read_text(encoding="utf-8"))
            occupied = set(reservations) | {path.name for path in articles.iterdir()}
            occupied.update(
                metadata["id"]
                for _, metadata, _, error in repo.scan()
                if not error and isinstance(metadata.get("id"), str)
            )
            if article_id.casefold() in {item.casefold() for item in occupied}:
                raise ValueError(
                    f"Article ID is already in use or reserved: {article_id}"
                )
            pending = {**reservations, article_id: date.today().isoformat()}
            staged.rename(destination)
            try:
                findings = repo.validate(
                    only_id=article_id, reservations_override=pending
                )
                errors = [
                    f"{path}: {message}"
                    for severity, path, message in findings
                    if severity == "Error"
                ]
                if errors:
                    raise ValueError(
                        "Article package failed validation:\n" + "\n".join(errors)
                    )
                write_json(registry, pending)
            except (OSError, ValueError, KeyError, TypeError, KeyboardInterrupt):
                # If the registry was written before an interrupt, leave the installed article.
                current = read_mapping(registry.read_text(encoding="utf-8"))
                if article_id not in current:
                    destination.rename(staged)
                raise
            return article_id, findings
    finally:
        lock.unlink()


def copy_package(repo, source, staged):
    article_id = None
    for item in sorted(source.iterdir()):
        if item.is_symlink():
            raise ValueError(
                f"Symbolic links are not allowed in a package: {item.name}"
            )
        if item.name == "assets" and item.is_dir():
            target = staged / "assets"
            target.mkdir()
            for asset in sorted(item.iterdir()):
                if (
                    asset.is_symlink()
                    or not asset.is_file()
                    or not ASSET.fullmatch(asset.name)
                ):
                    raise ValueError(f"Invalid package image: {asset.name}")
                (target / asset.name).write_bytes(package_image(asset))
            continue
        if (
            not item.is_file()
            or item.suffix != ".md"
            or item.stem not in repo.config["languages"]
        ):
            raise ValueError(
                f"Expected a configured <language>.md edition or assets/: {item.name}"
            )
        target = staged / item.name
        shutil.copyfile(item, target)
        metadata, _ = load_article(target)
        edition_id = metadata.get("id")
        if not isinstance(edition_id, str):
            raise ValueError(f"Set an article ID in {item.name}.")
        repo.article_path(edition_id, item.stem)
        if article_id is not None and edition_id != article_id:
            raise ValueError(
                "All editions in a package must share the same article ID."
            )
        article_id = edition_id
    if article_id is None:
        raise ValueError("The package contains no Markdown editions.")
    return article_id


def package_image(asset):
    with asset.open("rb") as stream:
        data = stream.read(MAX_IMAGE_BYTES + 1)
    try:
        if len(data) > MAX_IMAGE_BYTES or not IMAGE_TYPES[asset.suffix[1:]](data):
            raise ValueError("Invalid image or exceeds 8 MiB.")
    except ValueError as error:
        raise ValueError(f"{asset.name}: {error}") from error
    return data


def write_packages(repo, stream, *, article_id=None, include_pdfs=False):
    """Write reimportable Markdown folders and optional branded PDF editions."""
    if article_id is not None and not TOKEN.fullmatch(article_id):
        raise ValueError("Specify a valid article ID.")
    if include_pdfs and not pdf_available():
        raise ValueError("Install PDF support with python -m pip install -r requirements-pdf.txt.")
    packaged = set()
    folded_folders = {}
    paths = set()
    covers = {}
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for path, metadata, body, error in repo.scan():
            folder = path.parent.name
            if article_id is not None and folder != article_id:
                continue
            if error or path.is_symlink() or path.parent.is_symlink():
                raise ValueError(f"Resolve the unreadable or linked edition before export: {path.relative_to(repo.root)}")
            if (
                repo.article_path(folder, path.stem) != path
                or path.stem not in repo.config["languages"]
                or metadata.get("id") != folder
                or metadata.get("language") != path.stem
            ):
                raise ValueError(f"Fix the article ID or language before export: {path.relative_to(repo.root)}")
            if folded_folders.setdefault(folder.casefold(), folder) != folder:
                raise ValueError(f"Article IDs have conflicting folder names: {folder}")
            name = f"markdown/{folder}/{path.name}"
            if name.casefold() in paths:
                raise ValueError(f"Conflicting package file name: {name}")
            paths.add(name.casefold())
            archive.write(path, name)
            if cover_name := metadata.get("cover_pdf"):
                cover = theme_asset(repo, cover_name, {".pdf"})
                if cover.is_symlink() or any(
                    char in '\\/:*?"<>|' or ord(char) < 32 for char in cover.name
                ):
                    raise ValueError(f"Invalid package cover: {cover.name}")
                key = cover.name.casefold()
                if key not in covers:
                    archive.write(cover, f"branding/{cover.name}")
                    covers[key] = cover
                elif covers[key].name != cover.name:
                    raise ValueError(f"Conflicting package cover name: {cover.name}")
            if include_pdfs:
                archive.writestr(
                    f"pdf/{folder}/{path.stem}.pdf", export_pdf(repo, path, article=(metadata, body))
                )
            if folder in packaged:
                continue
            assets = repo.path("articles", folder, "assets")
            if assets.is_symlink() or (assets.exists() and not assets.is_dir()):
                raise ValueError(f"Invalid asset directory for {folder}.")
            for asset in sorted(assets.glob('*')):
                if not ASSET.fullmatch(asset.name):
                    continue
                if asset.is_symlink() or not asset.is_file():
                    raise ValueError(f"Invalid package image: {asset.name}")
                archive.writestr(f"markdown/{folder}/assets/{asset.name}", package_image(asset))
            packaged.add(folder)
        if not packaged:
            raise ValueError("No Markdown editions found to export.")
    return len(packaged)


def export_packages(repo, destination, *, article_id=None, include_pdfs=False):
    path = destination.resolve()
    if any(path.is_relative_to(repo.path(folder).resolve()) for folder in ("articles", "registry", "branding")):
        raise ValueError("Save the package ZIP outside the collection's source folders.")
    with destination.open("xb") as stream:
        try:
            return write_packages(repo, stream, article_id=article_id, include_pdfs=include_pdfs)
        except BaseException:
            stream.close()
            destination.unlink()
            raise
