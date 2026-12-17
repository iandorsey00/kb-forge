"""Extract editable, page-labeled text from PDFs with local Poppler tools."""

import json
import re
import shutil
from time import monotonic
from unicodedata import category

from .docx import ConversionCancelled
from .importing import MAX_MARKDOWN, MAX_SOURCE, Source
from .pdf_process import pdf_tool

MAX_PAGES = 100
MAX_SECONDS = 60
PAGE_COUNT = re.compile(rb"^Pages:[ \t]+([0-9]+)[ \t]*\r?$", re.M)
IMAGE_PAGE = re.compile(rb"^[ \t]*(\d+)[ \t]+\d+[ \t]+\w+", re.M)
UNUSABLE = re.compile(r"[\ufffd\x00-\x08\x0b\x0e-\x1f\x7f-\x9f\ufdd0-\ufdef\ufffe\uffff]")
MARKDOWN_SYNTAX = re.compile(r"([\\`*_[\]{}<>#+!|~&=])")
MARKDOWN_LINE = re.compile(r"^(-|\d+\.|\d+\))(?=\s|$)")


def text_tools():
    return {name: shutil.which(name) for name in ("pdfinfo", "pdftotext", "pdfimages")}


def literal_markdown(text):
    """Preserve text and paragraph boundaries without interpreting source punctuation."""
    lines = []
    for line in text.splitlines():
        line = MARKDOWN_SYNTAX.sub(r"\\\1", line.strip())
        line = MARKDOWN_LINE.sub(lambda match: match[0][:-1] + "\\" + match[0][-1], line)
        lines.append(line)
    return "\n".join(lines).strip()


def normalize_page(raw):
    text = raw.decode("utf-8", errors="replace")
    damaged = bool(UNUSABLE.search(text) or any(category(c) == "Co" for c in text))
    return UNUSABLE.sub("\ufffd", text).strip(), damaged


def usable(text):
    """Exclude blank pages and folios that carry no searchable prose."""
    return any(char.isalpha() for char in text) or sum(char.isdigit() for char in text) > 4


def page_numbers(numbers):
    return ", ".join(map(str, numbers))


def read_pdf(path, programs, check):
    if not 0 < path.stat().st_size <= MAX_SOURCE:
        raise ValueError("Choose a PDF up to 16 MiB.")
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise ValueError("The staged file does not have a PDF header.")
    info, info_warning = pdf_tool(programs["pdfinfo"], [str(path)], label="PDF inspection", check=check, limit=64 * 1024)
    pages = PAGE_COUNT.search(info)
    if re.search(rb"^Encrypted:[ \t]+yes\b", info, re.M | re.I):
        raise ValueError("Choose an unencrypted PDF.")
    if not pages or not 1 <= int(pages[1]) <= MAX_PAGES:
        raise ValueError(f"Use a readable PDF with 1 to {MAX_PAGES} pages. Split longer documents before importing.")
    count = int(pages[1])
    contents, text_warning = pdf_tool(
        programs["pdftotext"], ["-f", "1", "-l", str(count), "-enc", "UTF-8", "-eol", "unix", str(path), "-"],
        label="PDF text extraction", check=check, limit=MAX_MARKDOWN,
    )
    pieces = contents.split(b"\f")
    if len(pieces) != count + 1 or pieces[-1].strip():
        raise ValueError("The extracted text did not match the PDF page count. Save a fresh PDF before importing.")
    images, image_warning = pdf_tool(programs["pdfimages"], ["-list", str(path)],
                                     label="PDF image inspection", check=check, limit=256 * 1024)
    image_pages = sorted({int(number) for number in IMAGE_PAGE.findall(images)})
    return pieces[:-1], image_pages, info_warning or text_warning or image_warning


def convert_pdf(path, filename, *, cancelled):
    programs = text_tools()
    if not all(programs.values()):
        raise ValueError("Install local Poppler tools (pdfinfo, pdftotext and pdfimages) on the workspace host and retry.")
    deadline = monotonic() + MAX_SECONDS

    def check():
        if cancelled():
            raise ConversionCancelled
        if monotonic() >= deadline:
            raise ValueError(f"PDF conversion exceeded {MAX_SECONDS} seconds. Split the PDF and retry.")

    pages, image_pages, tool_warning = read_pdf(path, programs, check)
    warnings = ["PDF conversion retains text. Check reading order, columns and tables against the source. "
                "Rebuild any needed graphics, formatting and link targets in the proposal."]
    missing, damaged, sections = [], [], []
    for number, raw in enumerate(pages, 1):
        check()
        text, is_damaged = normalize_page(raw)
        if is_damaged:
            damaged.append(number)
        if not usable(text):
            missing.append(number)
        sections.append(f"## PDF page {number}\n\n" + (literal_markdown(text) or "No text was recovered from this page."))
    if len(missing) == len(pages):
        raise ValueError("No usable text was recovered. Choose a PDF with a text layer.")
    if image_pages:
        warnings.append("Raster images on PDF pages " + page_numbers(image_pages) + " were omitted.")
    if missing:
        warnings.append("No usable text was recovered from PDF pages " + page_numbers(missing) + ". Check the original pages.")
    if damaged:
        warnings.append("PDF text contains unreadable or unmapped characters on pages " + page_numbers(damaged) + ".")
    if tool_warning:
        warnings.append("The local PDF tools reported a problem. Compare all pages with the original.")
    metadata = json.dumps({"title": filename.rsplit(".", 1)[0][:200]}, ensure_ascii=False)
    edition = ("---\n" + metadata + "\n---\n\n" + "\n\n".join(sections) + "\n").encode("utf-8")
    if len(edition) > MAX_MARKDOWN:
        raise ValueError("The PDF proposal exceeds the 512 KiB Markdown limit. Split the PDF before importing.")
    return Source({"source.md": edition}, {}), warnings, bool(missing or damaged or image_pages or tool_warning)
