"""Import and export Markdown editions and their article-local assets."""

from zipfile import ZIP_DEFLATED, ZipFile

from .pdf import export_pdf, theme_asset
from .presentation import PDF_ASSET, validate_original_file
from .repository import ARTICLE_ASSET, IMAGE_TYPES, TOKEN
from .svg import MAX_IMAGE_BYTES


def import_package(repo, source, *, separate=False):
    """Maintain the existing explicit preservation command and Python API."""
    from .importing import install_import, load_sources

    packages = load_sources(source)
    if len(packages) != 1:
        raise ValueError("Select one article directory or use the staged import command.")
    plan = install_import(repo, next(iter(packages.values())), mode="preserve", separate=separate)
    return plan.article_id, plan.findings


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
                if not ARTICLE_ASSET.fullmatch(asset.name):
                    continue
                if asset.is_symlink() or not asset.is_file():
                    raise ValueError(f"Invalid package image: {asset.name}")
                archive_name = f"markdown/{folder}/assets/{asset.name}"
                if PDF_ASSET.fullmatch(asset.name):
                    archive.write(validate_original_file(asset), archive_name)
                else:
                    archive.writestr(archive_name, package_image(asset))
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
