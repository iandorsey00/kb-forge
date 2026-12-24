"""Portable article presentation settings and original PDF assets."""

from datetime import date
from pathlib import Path
import re
import shutil
from time import monotonic

MODES = {"article", "compact", "original-pdf"}
PDF_ASSET = re.compile(r"[a-z0-9][a-z0-9-]{0,100}\.pdf")
MAX_ORIGINAL_PDF = 64 * 1024 * 1024
MAX_PREVIEW_PAGES = 12
PNG = b"\x89PNG\r\n\x1a\n"


def validate_presentation(template):
    mode = template.get("presentation", "article")
    if not isinstance(mode, str) or mode not in MODES:
        raise ValueError("Document type presentation must be article, compact, or original-pdf.")
    for name in ("pdf_cover", "pdf_toc", "html_toc", "replace_static_contents"):
        if name in template and type(template[name]) is not bool:
            raise ValueError(f"Document type {name} must be a boolean.")


def presentation(repo, metadata):
    kind = metadata.get("type")
    return repo.templates.get(kind, {}) if isinstance(kind, str) else {}


def original_mode(repo, metadata):
    return presentation(repo, metadata).get("presentation") == "original-pdf"


def validate_original_file(path):
    from .importing import filesystem_link

    if (not path.is_file() or filesystem_link(path) or not 0 < path.stat().st_size <= MAX_ORIGINAL_PDF):
        raise ValueError("Use a regular article-local PDF up to 64 MiB.")
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise ValueError("The original asset is not a PDF.")
    return path


def original_pdf(repo, path, metadata, *, staged=None):
    if not original_mode(repo, metadata):
        return None
    name = metadata.get("original_pdf")
    if not isinstance(name, str) or not PDF_ASSET.fullmatch(name):
        raise ValueError("Choose an original_pdf asset with a lowercase PDF filename.")
    folder = staged.resolve() if staged is not None else repo.path("articles", path.parent.name)
    asset = folder / "assets" / name
    if asset.parent.resolve() != asset.parent.absolute():
        raise ValueError("Choose an original in the article's unlinked assets folder.")
    return validate_original_file(asset)


def valid_source_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?", value):
        return False
    try:
        date.fromisoformat({4: value + "-01-01", 7: value + "-01"}.get(len(value), value))
    except ValueError:
        return False
    return True


def original_pages(path):
    from .pdf_process import pdf_tool

    info, render = shutil.which("pdfinfo"), shutil.which("pdftoppm")
    if not info or not render:
        raise ValueError("Install local Poppler to render original pages.")
    deadline = monotonic() + 30

    def check():
        if monotonic() >= deadline:
            raise ValueError("The original PDF exceeded the preview time limit.")

    raw, _ = pdf_tool(info, [str(path)], label="Original PDF inspection", check=check, limit=64 * 1024)
    pages = re.search(rb"^Pages:[ \t]*(\d+)", raw, re.M)
    if not pages or not int(pages[1]):
        raise ValueError("The PDF page count is unavailable.")
    count = int(pages[1])
    previews, size = [], 0
    for number in range(1, min(count, MAX_PREVIEW_PAGES) + 1):
        image, _ = pdf_tool(render, ["-f", str(number), "-l", str(number), "-singlefile", "-scale-to", "1600",
                                      "-png", str(path)], label="Original PDF preview", check=check,
                            limit=4 * 1024 * 1024)
        if not image.startswith(PNG):
            raise ValueError("Poppler did not return a PDF page image.")
        size += len(image)
        if size > 12 * 1024 * 1024:
            break
        previews.append(image)
    return previews, count
