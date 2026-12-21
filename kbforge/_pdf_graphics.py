"""Detect drawing operations in a PDF inside the bounded PDF subprocess."""

import json
import sys

from pypdf import PdfReader

# A painted path can be a table rule or a diagram. Forms can contain text,
# drawings or images. Both warrant checking the original before approval.
PAINT = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"sh", b"Do", b"INLINE IMAGE"}


def drawing_pages(path, limit):
    with open(path, "rb") as stream:
        pages = PdfReader(stream).pages
        if len(pages) > limit:
            raise ValueError("Too many pages to inspect.")
        drawing = []
        for number, page in enumerate(pages, 1):
            contents = page.get_contents()
            if page.get("/Annots") or (contents is not None and any(op in PAINT for _, op in contents.operations)):
                drawing.append(number)
        return drawing


if __name__ == "__main__":
    print(json.dumps(drawing_pages(sys.argv[1], int(sys.argv[2]))))
