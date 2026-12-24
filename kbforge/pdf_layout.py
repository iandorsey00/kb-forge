"""Conservative editable PDF layout using bounded Poppler coordinates and crops."""

from collections import Counter
from contextlib import suppress
from math import ceil, floor, isfinite
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from .pdf_process import pdf_tool
from .repository import IMAGE_TYPES
from .svg import MAX_IMAGE_BYTES

MAX_CROPS = 24
MAX_CROP_BYTES = 32 * 1024 * 1024
MAX_LAYOUT = 2 * 1024 * 1024


def layout_xml(path, check):
    program = shutil.which("pdftohtml")
    if not program:
        raise ValueError("Install Poppler's pdftohtml to inspect original headings and figure positions.")
    with TemporaryDirectory(prefix="kbforge-pdf-layout-") as directory:
        folder = Path(directory)
        output = folder / "layout.xml"
        shutil.copyfile(path, folder / "source.pdf")

        def bounded_output():
            check()
            with suppress(FileNotFoundError):
                if output.stat().st_size > MAX_LAYOUT:
                    raise ValueError("The PDF layout exceeded the XML output limit.")

        _, uncertain = pdf_tool(
            program, ["-xml", "-dataurls", "-fmt", "png", "-zoom", "1", "-nomerge", "-q", "source.pdf", "layout"],
            label="PDF layout inspection", check=bounded_output, limit=MAX_LAYOUT, cwd=folder,
        )
        if not output.is_file():
            raise ValueError("Poppler did not write layout XML.")
        with output.open("rb") as stream:
            raw = stream.read(MAX_LAYOUT + 1)
        if len(raw) > MAX_LAYOUT:
            raise ValueError("The PDF layout exceeded the XML output limit.")
    raw = raw.replace(b'<!DOCTYPE pdf2xml SYSTEM "pdf2xml.dtd">', b"", 1)
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("Unexpected declaration in PDF layout output.")
    try:
        return ET.fromstring(raw), uncertain
    except ET.ParseError as error:
        raise ValueError("The PDF layout could not be read.") from error


def coordinates(element):
    values = tuple(float(element.attrib[key]) for key in ("left", "top", "width", "height"))
    if not all(isfinite(value) and abs(value) <= 100000 for value in values):
        raise ValueError("Unsupported PDF layout coordinates.")
    return values


def crop_pdf(path, page, dimensions, box, check):
    renderer = shutil.which("pdftoppm")
    if not renderer:
        raise ValueError("Install Poppler's pdftoppm to convert figures.")
    width, height = dimensions
    x, y, w, h = box
    if not (width > 0 and height > 0 and w > 0 and h > 0 and 0 <= x < width and 0 <= y < height):
        raise ValueError("A figure extends beyond the page or has an unsupported size.")
    scale = 1600 / max(width, height)
    left, top = floor(x * scale), floor(y * scale)
    right, bottom = ceil(min(x + w, width) * scale), ceil(min(y + h, height) * scale)
    data, _ = pdf_tool(
        renderer, ["-f", str(page), "-l", str(page), "-singlefile", "-scale-to", "1600",
                   "-x", str(left), "-y", str(top), "-W", str(right - left), "-H", str(bottom - top),
                   "-png", str(path)], label=f"PDF page {page} figure", check=check, limit=MAX_IMAGE_BYTES,
    )
    if not IMAGE_TYPES["png"](data):
        raise ValueError("A bounded figure crop could not be verified.")
    return data


def tokens(text):
    return Counter(re.findall(r"\w+", text.casefold()))


def text_lines(page):
    sizes = {node.attrib["id"]: int(node.attrib["size"]) for node in page.findall("fontspec")}
    lines = []
    for node in page.findall("text"):
        text = " ".join("".join(node.itertext()).split())
        if not text:
            continue
        left, top, width, height = coordinates(node)
        lines.append((top, left, width, height, sizes.get(node.get("font"), 0), text))
    return sorted(lines)


def render_page(path, number, page, original, fallback, literal, check, remaining):
    lines = text_lines(page)
    embedded = tokens(original)
    layout = tokens(" ".join(line[-1] for line in lines))
    if not embedded or sum((embedded & layout).values()) < .9 * sum(embedded.values()):
        return fallback, {}, True
    sizes = Counter()
    for _, _, _, _, font, text in lines:
        sizes[font] += len(text)
    body_size = sizes.most_common(1)[0][0]
    dimensions = (int(page.attrib["width"]), int(page.attrib["height"]))
    width, height = dimensions
    assets, cropped_bytes, figures, uncertain = {}, 0, [], False
    for index, node in enumerate(page.findall("image"), 1):
        left, top, w, h = coordinates(node)
        if w < 35 or h < 22 or w * h > .72 * width * height or len(figures) >= remaining[0]:
            uncertain = True
            continue
        # Cropping across an overlapping text line would duplicate editable text.
        if any(top < y + line_height and top + h > y and left < x + line_width and left + w > x
               for y, x, line_width, line_height, _, _ in lines):
            uncertain = True
            continue
        try:
            data = crop_pdf(path, number, dimensions, (left, top, w, h), check)
        except ValueError:
            check()
            uncertain = True
            continue
        if cropped_bytes + len(data) > remaining[1]:
            uncertain = True
            break
        name = f"page-{number}-figure-{index}.png"
        assets[name] = data
        cropped_bytes += len(data)
        figures.append((top, left, h, f"![Source figure, page {number}](assets/{name})"))
    elements = [(y, x, h, ("## " if font >= body_size * 1.4 else "### ") + literal(text)
                 if body_size and font >= body_size * 1.22 and 3 <= len(text) <= 120 else literal(text))
                for y, x, _, h, font, text in lines]
    for first, second in zip(lines, lines[1:]):
        if abs(first[0] - second[0]) < min(first[3], second[3]) / 2 and abs(first[1] - second[1]) > width / 4:
            uncertain = True
    # Keep the recovered text separate from figure captions and page evidence.
    body, pending, last = [], [], None
    for top, _, height, content in sorted([*elements, *figures]):
        block = content.startswith(("## ", "### ", "!["))
        if pending and (block or last is not None and top - last > max(4, height * .8)):
            body.append(" ".join(pending))
            pending = []
        if block:
            body.append(content)
        else:
            pending.append(content)
        last = top + height
    if pending:
        body.append(" ".join(pending))
    return "\n\n".join(body), assets, uncertain


def editable_layout(path, extracted, sections, recognized, literal, check):
    notices = ["Review the recovered headings and reading order against the original PDF."]
    try:
        data, uncertain = layout_xml(path, check)
    except (OSError, ValueError) as error:
        check()
        reason = str(error) if isinstance(error, ValueError) else "The isolated layout output could not be opened."
        return sections, {}, notices + [reason], True
    pages = data.findall("page")
    if len(pages) != len(sections):
        return sections, {}, notices + ["Layout output did not match the original page count."], True
    output, assets, skipped, used = [], {}, [], 0
    for number, (page, (text, _), fallback) in enumerate(zip(pages, extracted, sections), 1):
        if number in recognized:
            output.append(fallback)
            continue
        try:
            body, figures, review = render_page(path, number, page, text, fallback, literal, check,
                                                (MAX_CROPS - len(assets), MAX_CROP_BYTES - used))
        except (KeyError, ValueError, OSError):
            check()
            body, figures, review = fallback, {}, True
        output.append(body)
        assets.update(figures)
        used += sum(map(len, figures.values()))
        if review:
            skipped.append(str(number))
    if skipped or uncertain:
        pages = " on PDF pages " + ", ".join(skipped) if skipped else ""
        notices.append("Some hierarchy, reading order, or figure placement could not be verified" + pages
                       + ". Compare the original pages.")
    return output, assets, notices, bool(skipped or uncertain)
