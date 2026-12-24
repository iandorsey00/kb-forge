"""Read conservative text and image positions in a bounded PDF subprocess."""

import json
from math import hypot, isfinite
import sys

from pypdf import PdfReader

MAX_ELEMENTS = 2500
MAX_TEXT = 512 * 1024


def point(matrix, x, y):
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def inspect_page(page):
    left, bottom, right, top = map(float, page.mediabox)
    width, height = right - left, top - bottom
    lines, images = [], []
    uncertain = bool(page.rotation or page.get("/UserUnit", 1) != 1)
    result = {"width": width, "height": height, "lines": lines, "images": images}
    if uncertain or not all(isfinite(value) and 0 < value < 100000 for value in (width, height)):
        return {**result, "uncertain": True}
    resources = page.get("/Resources")
    xobjects = resources.get_object().get("/XObject") if resources else None
    xobjects = xobjects.get_object() if xobjects else {}
    seen_text = 0

    def text_position(text, user, matrix, font, size):
        nonlocal uncertain, seen_text
        text = " ".join(text.split())
        if not text:
            return
        seen_text += len(text)
        if len(lines) >= MAX_ELEMENTS or seen_text > MAX_TEXT:
            uncertain = True
            return
        x, y = point(user, *point(matrix, 0, 0))
        size = size * hypot(matrix[0], matrix[1]) * hypot(user[0], user[1])
        if abs(matrix[1]) > .01 or abs(user[1]) > .01 or not all(isfinite(v) for v in (x, y, size)) or not 0 < size < 250:
            uncertain = True
            return
        # Used only for detecting overlaps. The renderer crops figures from the original.
        line_width = min(width, size * len(text) * .55)
        lines.append([top - y - size, x - left, line_width, size * 1.22, round(size, 1), text])

    def figure_position(operator, args, matrix, text_matrix):
        nonlocal uncertain
        if operator == b"INLINE IMAGE":
            uncertain = True
        if operator != b"Do" or not args or args[0] not in xobjects:
            return
        item = xobjects[args[0]].get_object()
        if item.get("/Subtype") != "/Image" or abs(matrix[1]) > .01 or abs(matrix[2]) > .01:
            uncertain = True
            return
        if len(images) >= MAX_ELEMENTS or not all(isfinite(value) for value in matrix):
            uncertain = True
            return
        x1, y1 = point(matrix, 0, 0)
        x2, y2 = point(matrix, 1, 1)
        images.append([min(x1, x2) - left, top - max(y1, y2), abs(x2 - x1), abs(y2 - y1)])

    page.extract_text(visitor_text=text_position, visitor_operand_before=figure_position)
    return {**result, "uncertain": uncertain}


def inspect_layout(path, limit):
    with open(path, "rb") as source:
        pages = PdfReader(source).pages
        if not 1 <= len(pages) <= limit:
            raise ValueError("Unsupported page count for layout inspection.")
        return [inspect_page(page) for page in pages]


if __name__ == "__main__":
    print(json.dumps(inspect_layout(sys.argv[1], int(sys.argv[2])), ensure_ascii=True))
