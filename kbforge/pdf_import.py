"""Extract editable, page-labeled text with local Poppler and optional Tesseract."""

from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryFile
from time import monotonic
from unicodedata import category

from .docx import ConversionCancelled
from .importing import MAX_MARKDOWN, MAX_SOURCE, Source
from .pdf_process import pdf_tool

MAX_PAGES = 100
MAX_SECONDS = 60
MAX_OCR_PAGES = 20
MAX_OCR_IMAGE = 8 * 1024 * 1024
MAX_OCR_RESULT = 2 * 1024 * 1024
OCR_LANGUAGES = {"": "Off", "eng": "English", "chi_sim": "Simplified Chinese"}
PDF_TEXT_NOTE = ("PDF conversion retains text. Check reading order, columns and tables against the source. "
                 "Rebuild any needed graphics, formatting and link targets in the proposal.")
PDF_UNVERIFIED_GRAPHICS = "PDF graphics could not be checked. Compare the proposal with the original pages."
TSV_HEADER = b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
FOLIO = re.compile(r"(?:page[ \t]+)?[0-9]{1,4}(?:\s*(?:of|/)\s*[0-9]{1,4})?", re.I)
PAGE_COUNT = re.compile(rb"^Pages:[ \t]+([0-9]+)[ \t]*\r?$", re.M)
IMAGE_PAGE = re.compile(rb"^[ \t]*(\d+)[ \t]+\d+[ \t]+\w+", re.M)
UNUSABLE = re.compile(r"[\ufffd\x00-\x08\x0b\x0e-\x1f\x7f-\x9f\ufdd0-\ufdef\ufffe\uffff]")
MARKDOWN_SYNTAX = re.compile(r"([\\`*_[\]{}<>#+!|~&=])")
MARKDOWN_LINE = re.compile(r"^(-+|\d+\.|\d+\))(?=\s|$)")


def text_tools():
    return {name: shutil.which(name) for name in ("pdfinfo", "pdftotext", "pdfimages")}


def ocr_tools():
    return {name: shutil.which(name) for name in ("pdftoppm", "tesseract")}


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
    return not FOLIO.fullmatch(text) and any(char.isalnum() for char in text)


def page_numbers(numbers):
    return ", ".join(map(str, numbers))


def read_pdf(path, programs, check):
    if not 0 < path.stat().st_size <= MAX_SOURCE:
        raise ValueError("Choose a PDF up to 16 MiB.")
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise ValueError("The staged file does not have a PDF header.")
    info, info_warning = pdf_tool(programs["pdfinfo"], ["-enc", "UTF-8", str(path)], label="PDF inspection", check=check, limit=64 * 1024)
    pages = PAGE_COUNT.search(info)
    if re.search(rb"^Encrypted:[ \t]+yes\b", info, re.M | re.I):
        raise ValueError("Choose an unencrypted PDF.")
    if not pages or not 1 <= int(pages[1]) <= MAX_PAGES:
        raise ValueError(f"Use a readable PDF with 1 to {MAX_PAGES} pages. Split longer documents before importing.")
    count = int(pages[1])
    # Preserve visible rows for Markdown escaping. Default reading order can join and dehyphenate lines.
    contents, text_warning = pdf_tool(
        programs["pdftotext"], ["-layout", "-f", "1", "-l", str(count), "-enc", "UTF-8", "-eol", "unix", str(path), "-"],
        label="PDF text extraction", check=check, limit=MAX_MARKDOWN,
    )
    pieces = contents.split(b"\f")
    if len(pieces) != count + 1 or pieces[-1].strip():
        raise ValueError("The extracted text did not match the PDF page count. Save a fresh PDF before importing.")
    images, image_warning = pdf_tool(programs["pdfimages"], ["-list", str(path)],
                                     label="PDF image inspection", check=check, limit=256 * 1024)
    image_pages = sorted({int(number) for number in IMAGE_PAGE.findall(images)})
    title = re.search(rb"^Title:[ \t]*(.*)$", info, re.M)
    return pieces[:-1], image_pages, info_warning or text_warning or image_warning, (
        normalize_page(title[1])[0][:200] if title else ""
    )


def ocr_programs(language, check):
    programs = ocr_tools()
    if not all(programs.values()):
        raise ValueError("Install local Tesseract and Poppler's pdftoppm on the workspace host to use OCR.")
    raw, _ = pdf_tool(programs["tesseract"], ["--list-langs"], label="OCR language inspection",
                      check=check, limit=64 * 1024)
    available = set(raw.decode("utf-8", errors="replace").splitlines())
    if language not in available:
        raise ValueError(f"Install the local Tesseract language pack {language} and retry.")
    return programs


def ocr_lines(raw):
    """Read Tesseract's word confidences and keep low-confidence text for review."""
    header, _, payload = raw.partition(b"\n")
    if header.rstrip(b"\r") != TSV_HEADER:
        raise ValueError("Local OCR returned an unreadable page report.")
    lines, words = [], []
    previous = None
    weak = 0
    for row in payload.decode("utf-8", errors="replace").split("\n"):
        fields = row.split("\t", 11)
        if fields[0] != "5":
            continue
        if len(fields) != 12:
            raise ValueError("Local OCR returned an unreadable word.")
        word = fields[-1].strip()
        if not word:
            continue
        try:
            confidence = float(fields[-2])
        except ValueError:
            confidence = -1
        weak += not isfinite(confidence) or confidence < 70
        line = fields[1:5]
        if words and line != previous:
            lines.append(" ".join(words))
            words = []
            if line[:3] != previous[:3]:
                lines.append("")
        words.append(word)
        previous = line
    if words:
        lines.append(" ".join(words))
    text, damaged = normalize_page("\n".join(lines).encode("utf-8"))
    return text, weak, damaged


def ocr_page(path, number, language, programs, check):
    image, render_warning = pdf_tool(
        programs["pdftoppm"], ["-f", str(number), "-l", str(number), "-singlefile", "-scale-to", "2200",
                              "-gray", "-png", str(path)],
        label=f"PDF page {number} rasterization", check=check, limit=MAX_OCR_IMAGE,
    )
    if not image.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("The local PDF tool did not produce a readable page image.")
    with TemporaryFile() as source:
        source.write(image)
        source.seek(0)
        result, ocr_warning = pdf_tool(
            programs["tesseract"],
            ["stdin", "stdout", "-l", language, "--dpi", "200", "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_txt=0"],
            source=source,
            label=f"PDF page {number} OCR", check=check, limit=MAX_OCR_RESULT,
        )
    text, weak, damaged = ocr_lines(result)
    return text, weak, damaged or render_warning or ocr_warning


@dataclass
class PDFExtraction:
    proposal: Source | None
    warnings: list
    loss: bool
    text: str
    coverage: str
    title: str
    pages: tuple = ()


def graphics_warnings(path, count, check):
    try:
        output, uncertain = pdf_tool(
            sys.executable, ["-I", str(Path(__file__).with_name("_pdf_graphics.py")), str(path), str(count)],
            label="PDF graphics inspection", check=check, limit=4096,
        )
        pages = json.loads(output)
    except (ValueError, OSError):
        return [PDF_UNVERIFIED_GRAPHICS]
    warnings = []
    if pages:
        warnings.append("Drawings, vector graphics, or other visual elements on PDF pages " + page_numbers(pages)
                        + " may be missing from Markdown. Compare the rendered original pages.")
    if uncertain:
        warnings.append(PDF_UNVERIFIED_GRAPHICS)
    return warnings


def extract_pdf(path, filename, *, cancelled, ocr_language="", editable_layout=False):
    if ocr_language not in OCR_LANGUAGES:
        raise ValueError("Choose a supported local OCR language.")
    programs = text_tools()
    if not all(programs.values()):
        raise ValueError("Install local Poppler tools (pdfinfo, pdftotext and pdfimages) on the workspace host and retry.")
    deadline = monotonic() + MAX_SECONDS

    def check():
        if cancelled():
            raise ConversionCancelled
        if monotonic() >= deadline:
            raise ValueError(f"PDF conversion exceeded {MAX_SECONDS} seconds. Split the PDF and retry.")

    pages, image_pages, tool_warning, title = read_pdf(path, programs, check)
    extracted = [normalize_page(raw) for raw in pages]
    needs_ocr = {number for number, (text, _) in enumerate(extracted, 1)
                 if not usable(text) or (number in image_pages and sum(c.isalnum() for c in text) < 32)}
    ocr = {}
    if ocr_language and needs_ocr:
        if len(needs_ocr) > MAX_OCR_PAGES:
            raise ValueError(f"Local OCR supports up to {MAX_OCR_PAGES} pages per file. Split the scanned PDF and retry.")
        ocr = ocr_programs(ocr_language, check)
    warnings = [PDF_TEXT_NOTE]
    missing, damaged, sections, recognized, failures, weak_pages = [], [], [], [], [], []
    searchable = []
    evidence = []
    for number, (text, is_damaged) in enumerate(extracted, 1):
        check()
        if ocr and number in needs_ocr:
            try:
                scanned, weak, warning = ocr_page(path, number, ocr_language, ocr, check)
            except ValueError:
                check()
                failures.append(number)
            else:
                if usable(scanned):
                    recognized.append(number)
                    if weak:
                        weak_pages.append(number)
                    if warning:
                        tool_warning = True
                    portions = [f"## PDF page {number} (OCR)"]
                    if text:
                        portions.extend(("Embedded PDF text", literal_markdown(text), "Local OCR text"))
                    searchable.append("\n".join(filter(None, (text, scanned))))
                    evidence.append((number, searchable[-1], True))
                    portions.append(literal_markdown(scanned))
                    sections.append("\n\n".join(portions))
                    if is_damaged:
                        damaged.append(number)
                    continue
                failures.append(number)
        if is_damaged:
            damaged.append(number)
        if not usable(text):
            missing.append(number)
        else:
            searchable.append(text)
            evidence.append((number, text, False))
        sections.append(f"## PDF page {number}\n\n" + (literal_markdown(text) or "No text was recovered from this page."))
    if len(missing) == len(pages):
        message = ("No usable text was recovered by local OCR. Check the scan and selected language or provide a text PDF."
                   if ocr else "No usable text was recovered. Choose a PDF with a text layer or enable local OCR and retry.")
        return PDFExtraction(None, [message], True, "", "metadata", title)
    if image_pages:
        warnings.append("Compare raster images on PDF pages " + page_numbers(image_pages) + " with the recovered figures."
                        if editable_layout else "Raster images on PDF pages " + page_numbers(image_pages) + " were omitted.")
    if missing:
        warnings.append("No usable text was recovered from PDF pages " + page_numbers(missing) + ". Check the original pages.")
    if damaged:
        warnings.append("PDF text contains unreadable or unmapped characters on pages " + page_numbers(damaged) + ".")
    if recognized:
        warnings.append(f"Local OCR ({OCR_LANGUAGES[ocr_language]}) produced approximate text on PDF pages " +
                        page_numbers(recognized) + ". Check it against the scan.")
    if weak_pages:
        warnings.append("Low-confidence OCR words were retained on PDF pages " + page_numbers(weak_pages) + ".")
    if failures:
        warnings.append("Local OCR could not recover usable text on PDF pages " + page_numbers(failures) + ". Embedded text was kept.")
    if not ocr and needs_ocr - set(missing):
        warnings.append("PDF pages " + page_numbers(sorted(needs_ocr - set(missing))) +
                        " have raster images and little embedded text. Check them for scanned text.")
    if tool_warning:
        warnings.append("The local PDF tools reported a problem. Compare all pages with the original.")
    graphics = graphics_warnings(path, len(pages), check)
    warnings.extend(graphics)
    assets, layout_loss = {}, False
    if editable_layout:
        from .pdf_layout import editable_layout as recover_layout

        sections, assets, notices, layout_loss = recover_layout(path, extracted, sections, recognized, literal_markdown, check)
        warnings.extend(notices)
    metadata = json.dumps({"title": filename.rsplit(".", 1)[0][:200]}, ensure_ascii=False)
    edition = ("---\n" + metadata + "\n---\n\n" + "\n\n".join(sections) + "\n").encode("utf-8")
    proposal = Source({"source.md": edition}, assets) if len(edition) <= MAX_MARKDOWN else None
    if proposal is None:
        warnings.append("The extracted Markdown exceeds the 512 KiB article import limit.")
    loss = bool(missing or damaged or image_pages or tool_warning or recognized or failures or graphics or layout_loss)
    coverage = "partial" if missing or damaged or tool_warning or recognized or failures else "full"
    return PDFExtraction(proposal, warnings, loss, "\n\n".join(searchable), coverage, title, tuple(evidence))


def convert_pdf(path, filename, *, cancelled, ocr_language="", editable_layout=False):
    result = extract_pdf(path, filename, cancelled=cancelled, ocr_language=ocr_language, editable_layout=editable_layout)
    if result.coverage == "metadata":
        raise ValueError(result.warnings[0])
    if result.proposal is None:
        raise ValueError("The PDF proposal exceeds the 512 KiB Markdown limit. Split the PDF before importing.")
    return result.proposal, result.warnings, result.loss


def probe_pdf_tools(*, ocr_language=""):
    """Exercise the same isolated worker with a tiny, known text PDF."""
    from tempfile import TemporaryDirectory
    from .pdf_layout import crop_pdf, read_layout

    if ocr_language not in OCR_LANGUAGES:
        raise ValueError("Choose a supported local OCR language.")
    deadline = monotonic() + 15

    def check():
        if monotonic() >= deadline:
            raise ValueError("The isolated PDF tool check timed out.")

    programs = text_tools()
    if not all(programs.values()):
        raise ValueError("Install Poppler's pdfinfo, pdftotext, and pdfimages.")
    text = b"BT /F1 14 Tf 25 150 Td (KB Forge worker check) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 240] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(text)).encode() + b" >>\nstream\n" + text + b"\nendstream",
    ]
    pdf = b"%PDF-1.4\n"
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{number} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode()
    pdf += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    pdf += f"trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    with TemporaryDirectory(prefix="kbforge-pdf-check-") as directory:
        path = Path(directory) / "worker.pdf"
        path.write_bytes(pdf)
        pages, _, _, _ = read_pdf(path, programs, check)
        if len(pages) != 1 or b"KB Forge worker check" not in pages[0]:
            raise ValueError("The isolated PDF worker returned unexpected text.")
        positioned, _ = read_layout(path, 1, check)
        if not any(line[-1] == "KB Forge worker check" for line in positioned[0]["lines"]):
            raise ValueError("The isolated layout reader returned unexpected text.")
        crop_pdf(path, 1, (300, 240), (10, 10, 50, 50), check)
        if ocr_language:
            tools = ocr_programs(ocr_language, check)
            text, _, _ = ocr_page(path, 1, ocr_language, tools, check)
            if not usable(text):
                raise ValueError("Local OCR could not read the isolated check page.")
