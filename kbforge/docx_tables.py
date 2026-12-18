"""Recover readable Word table cells when GFM cannot represent their layout."""

import re
from unicodedata import normalize
from xml.dom import Node, minidom

WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MATH = "http://schemas.openxmlformats.org/officeDocument/2006/math"
TABLE_PLACEHOLDER = re.compile(rb"(?m)^[ \t]*(?:>[ \t]*)*\[TABLE\][ \t]*\r?$")
TABLE_LAYOUT = "layout"
TABLE_LOSS = "loss"
IMAGES = {"drawing", "pict"}
OMITTED = IMAGES | {"object", "altChunk", "sym", "instrText", "footnoteReference", "endnoteReference"}


def elements(node):
    return [child for child in node.childNodes if child.nodeType == Node.ELEMENT_NODE]


def word_name(node):
    return node.localName if node.namespaceURI == WORD else ""


def child_named(node, name):
    return next((child for child in elements(node) if word_name(child) == name), None)


def accepted(node):
    tag = word_name(node)
    if tag in ("del", "moveFrom"):
        return False
    if tag == "tr":
        props = child_named(node, "trPr")
        return props is None or child_named(props, "del") is None
    if tag == "tc":
        props = child_named(node, "tcPr")
        return props is None or child_named(props, "cellDel") is None
    return True


def descendants(node, name, *, stop=()):
    for child in elements(node):
        if accepted(child):
            tag = word_name(child)
            if tag == name:
                yield child
            elif tag not in stop:
                yield from descendants(child, name, stop=stop)


def table_rows(table):
    return list(descendants(table, "tr", stop=("tbl",)))


def row_cells(row):
    return list(descendants(row, "tc", stop=("tbl",)))


def cell_paragraphs(cell):
    return list(descendants(cell, "p", stop=("tbl",)))


def paragraph_text(node):
    parts = []
    for child in elements(node):
        tag = word_name(child)
        if not accepted(child) or tag in OMITTED:
            continue
        if tag == "t":
            parts.extend(text.data for text in child.childNodes if text.nodeType == Node.TEXT_NODE)
        elif tag in ("br", "cr", "tab"):
            parts.append(" ")
        else:
            parts.append(paragraph_text(child))
    return "".join(parts)


def paragraph(document, text):
    prefix = document.documentElement.prefix
    namespace = prefix + ":" if prefix else ""
    node = document.createElementNS(WORD, namespace + "p")
    run = node.appendChild(document.createElementNS(WORD, namespace + "r"))
    value = run.appendChild(document.createElementNS(WORD, namespace + "t"))
    value.appendChild(document.createTextNode(text))
    return node


def cell_objects(cell):
    images, opaque = 0, False
    for child in elements(cell):
        if not accepted(child):
            continue
        tag = word_name(child)
        if tag in IMAGES:
            images += 1
        elif tag in OMITTED or (child.namespaceURI == MATH and child.localName == "oMath"):
            opaque = True
        else:
            child_images, child_opaque = cell_objects(child)
            images += child_images
            opaque |= child_opaque
    return images, opaque


def inspect_cells(rows):
    text, images, opaque, complex_layout = [], 0, False, not rows
    for row in rows:
        cells = row_cells(row)
        complex_layout |= not cells
        for cell in cells:
            paragraphs = cell_paragraphs(cell)
            text.extend(paragraph_text(p) for p in paragraphs)
            properties = child_named(cell, "tcPr")
            if properties is not None:
                span = child_named(properties, "gridSpan")
                complex_layout |= span is not None and span.getAttributeNS(WORD, "val") != "1"
                complex_layout |= any(word_name(child) in ("vMerge", "hMerge") for child in elements(properties))
            complex_layout |= len(paragraphs) > 1 or any(descendants(cell, "tbl"))
            complex_layout |= any(descendants(cell, "numPr"))
            cell_images, cell_opaque = cell_objects(cell)
            images += cell_images
            opaque |= cell_opaque
    return complex_layout, "".join(text), images, opaque


def table_text(table, *, nested=False):
    """Replace a table with labeled Word paragraphs in source row and cell order."""
    def line(text):
        return paragraph(table.ownerDocument, text)

    output = [line("Nested table (cell text in document order)." if nested
                   else "Table layout simplified. Cell text in document order.")]
    readable, incomplete = False, False
    for row_number, row in enumerate(table_rows(table), 1):
        for cell_number, cell in enumerate(row_cells(row), 1):
            text = " / ".join(text for p in cell_paragraphs(cell) if (text := paragraph_text(p).strip()))
            if text:
                output.append(line(f"Row {row_number}, cell {cell_number}: {text}"))
                readable = True
            for child in descendants(cell, "tbl"):
                output.append(line(f"Nested table in row {row_number}, cell {cell_number}."))
                blocks, recovered, child_incomplete = table_text(child, nested=True)
                output.extend(blocks)
                readable |= recovered
                incomplete |= child_incomplete
    if not readable:
        output.append(line("Table cell text could not be recovered. Check the original Word document."))
    return output, readable, incomplete or not readable


def prepare_tables(document, check, *, flatten_all=False):
    """Work only on validated Word XML. Return a text inventory for each retained table."""
    remaining = []
    review = ""

    def visit(parent):
        nonlocal review
        for child in elements(parent):
            if not accepted(child):
                continue
            if word_name(child) != "tbl":
                visit(child)
                continue
            check()
            complex_layout, text, images, opaque = inspect_cells(table_rows(child))
            if flatten_all or complex_layout or opaque:
                fallback, readable, incomplete = table_text(child)
                lost = incomplete or bool(images or opaque)
                if (images or opaque) and readable:
                    fallback.append(paragraph(parsed, "Some table cell content could not be recovered. Check the original Word document."))
                for node in fallback:
                    parent.insertBefore(node, child)
                parent.removeChild(child)
                child.unlink()
                if review != TABLE_LOSS:
                    review = TABLE_LOSS if lost else TABLE_LAYOUT
            else:
                remaining.append((text, images))

    # Retain Word namespace declarations, including prefixes used by compatibility attributes.
    with minidom.parseString(document) as parsed:
        visit(parsed.documentElement)
        return (parsed.toxml(encoding="utf-8") if review else document), review, remaining


def comparison_text(value):
    return "".join(normalize("NFKC", value).split())


def ast_tables(value):
    if isinstance(value, list):
        for child in value:
            yield from ast_tables(child)
    elif isinstance(value, dict):
        if value.get("t") == "Table":
            yield value["c"]
        else:
            yield from ast_tables(value.get("c"))


def table_content(value, text, images):
    if isinstance(value, list):
        for child in value:
            table_content(child, text, images)
    elif isinstance(value, dict):
        kind, content = value.get("t"), value.get("c")
        if kind == "Str":
            text.append(content)
        elif kind in ("Code", "CodeBlock"):
            text.append(content[1])
        else:
            if kind == "Image":
                images.append(None)
            table_content(content, text, images)


def tables_kept(ast, expected):
    tables = list(ast_tables(ast["blocks"]))
    if len(tables) < len(expected):
        return False
    for table, (source_text, source_images) in zip(tables, expected):
        text, images = [], []
        table_content(table, text, images)
        # Ignore Word run boundaries and whitespace, but retain source order.
        rendered = iter(comparison_text("".join(text)))
        if len(images) < source_images or not all(char in rendered for char in comparison_text(source_text)):
            return False
    return True
