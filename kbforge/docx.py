"""Convert bounded Word documents to portable Markdown with local Pandoc."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import PurePosixPath
import re
import shutil
from stat import S_IFDIR, S_IFMT, S_IFREG
import subprocess
from tempfile import TemporaryFile
from threading import Thread
from time import monotonic
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import ParseError, iterparse
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

from .docx_tables import TABLE_PLACEHOLDER, prepare_tables, tables_kept
from .importing import MAX_ENTRIES, MAX_EXPANDED, MAX_MARKDOWN, MAX_SOURCE, Source, asset_bytes
from .repository import IMAGE_TYPES, inline_text, markdown_nodes
from .svg import MAX_IMAGE_BYTES

MAX_ASSETS = 32
MAX_AST = 8 * 1024 * 1024
MAX_SECONDS = 60
MAX_XML_NODES = 150_000
OOXML = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MEDIA = "word/media/"
REQUIRED = {"[Content_Types].xml", "word/document.xml", "_rels/.rels"}
LIMIT = "The DOCX exceeds the 256-entry or 48 MiB expanded package limit."
DOCX_LAYOUT_NOTE = "Word page layout, headers and footers are outside the Markdown proposal."
WIDTH = re.compile(r"([0-9]{1,8}(?:\.[0-9]{1,16})?)(px|in|cm|mm|pt|pc|%)?")
PIXELS_PER_UNIT = {"px": 1, "in": 96, "cm": 96 / 2.54, "mm": 96 / 25.4, "pt": 96 / 72, "pc": 16}


class ConversionCancelled(Exception):
    """The staged source is kept for a later retry."""


def converter_path():
    return shutil.which("pandoc")


def safe_link(value):
    if not value or any(ord(char) < 32 or char == "\\" for char in value):
        return False
    try:
        url = urlsplit(value)
        return (value.startswith("#") or
                (url.scheme in ("https", "http") and bool(url.hostname)) or
                (url.scheme == "mailto" and bool(url.path)))
    except ValueError:
        return False


def check_relationship(name, node, warnings):
    target = node.get("Target", "")
    mode = node.get("TargetMode", "Internal").casefold()
    if mode == "external":
        if not node.get("Type", "").endswith("/hyperlink"):
            raise ValueError("The DOCX links to an external resource. Embed images and remove linked objects before importing.")
        if not safe_link(target):
            warnings.add("An unsupported hyperlink was removed. Check link destinations.")
        return
    try:
        url = urlsplit(target)
    except ValueError:
        raise ValueError("The DOCX contains an invalid package relationship.") from None
    path = unquote(url.path)
    if mode != "internal" or url.scheme or url.netloc or url.query or "\\" in path or path.startswith("//"):
        raise ValueError("The DOCX contains an invalid package relationship.")
    parts = [] if path.startswith("/") else list(PurePosixPath(name).parts[:-2])
    for part in path.split("/"):
        if part == "..":
            if not parts:
                raise ValueError("A DOCX relationship points outside the package.")
            parts.pop()
        elif part and part != ".":
            parts.append(part)


def inspect_xml(name, data, check, warnings, budget):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        text = data.decode("utf-8-sig")
    # OOXML parts need no entity declarations. Reject before invoking an XML reader.
    if "\0" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
        raise ValueError("DOCX XML must use UTF-8 or BOM-marked UTF-16 without DTDs or entities.")
    if name == "[Content_Types].xml" and "macroEnabled" in text:
        raise ValueError("Save the document as a macro-free DOCX.")
    has_tables = False
    stack = []
    for event, node in iterparse(BytesIO(data), events=("start", "end")):
        if event == "end":
            stack.pop()
            if stack:
                stack[-1].remove(node)
            continue
        stack.append(node)
        has_tables |= node.tag == OOXML + "tbl"
        budget[0] -= 1
        if len(stack) > 64 or budget[0] < 0:
            raise ValueError("The DOCX contains too much nested XML for this import.")
        if budget[0] % 1024 == 0:
            check()
        if node.tag == RELS + "Relationship":
            check_relationship(name, node, warnings)
        if node.tag in (OOXML + "txbxContent", OOXML + "object", OOXML + "altChunk", OOXML + "pict"):
            warnings.add("Review text boxes, embedded objects and drawings. Some may be simplified or omitted.")
        if node.tag in (OOXML + "ins", OOXML + "del", OOXML + "moveFrom", OOXML + "moveTo"):
            warnings.add("The conversion uses the accepted text from tracked changes.")
        if node.tag in (OOXML + "commentRangeStart", OOXML + "commentReference"):
            warnings.add("Word comments are omitted.")
        if node.tag == OOXML + "sectPr" and name == "word/document.xml":
            warnings.add(DOCX_LAYOUT_NOTE)
        if node.tag in (OOXML + "headerReference", OOXML + "footerReference"):
            warnings.add("The document uses headers or footers. Check them for content to carry into Markdown.")


    return has_tables


def package_media(file, package, check, *, flatten_tables=False):
    """Give Pandoc a clean copy of the bounded ZIP entries we actually read."""
    if not 0 < file.stat().st_size <= MAX_SOURCE:
        raise ValueError("Choose a DOCX up to 16 MiB.")
    names, warnings, images = set(), set(), {}
    expanded = built_size = 0
    table_review, tables = "", []
    budget = [MAX_XML_NODES]
    try:
        with ZipFile(file) as archive, ZipFile(package, "w") as clean:
            if len(archive.infolist()) > MAX_ENTRIES:
                raise ValueError(LIMIT)
            for entry in archive.infolist():
                check()
                name = entry.filename.rstrip("/")
                if (entry.orig_filename != entry.filename or name.casefold() in names
                        or any(not re.fullmatch(r"[\w.\[\] -]+", part) or part.endswith((" ", "."))
                               for part in name.split("/"))
                        or S_IFMT(entry.external_attr >> 16) not in (0, S_IFDIR if entry.is_dir() else S_IFREG)):
                    raise ValueError("The DOCX contains an unsafe or duplicate package path.")
                names.add(name.casefold())
                if name.casefold().endswith("vbaproject.bin"):
                    raise ValueError("Save the document as a macro-free DOCX.")
                if entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                    raise ValueError("Save a new, unencrypted DOCX.")
                if entry.is_dir():
                    if entry.file_size:
                        raise ValueError(LIMIT)
                    continue
                if name.count("/") > 8:
                    raise ValueError("The DOCX contains an overly nested package path.")
                if expanded + entry.file_size > MAX_EXPANDED:
                    raise ValueError(LIMIT)
                with archive.open(entry) as stream:
                    # Also check actual decompression, length and CRC for every entry.
                    if name.startswith(MEDIA) and entry.file_size > MAX_IMAGE_BYTES:
                        raise ValueError("An embedded image exceeds 8 MiB. Resize it before importing.")
                    data = stream.read(entry.file_size + 1)
                if len(data) != entry.file_size:
                    raise ValueError("The DOCX has an invalid package entry size.")
                expanded += len(data)
                if name.lower().endswith((".xml", ".rels")):
                    has_tables = inspect_xml(name, data, check, warnings, budget)
                    if name == "word/document.xml" and has_tables:
                        data, table_review, tables = prepare_tables(data, check, flatten_all=flatten_tables)
                built_size += len(data)
                if built_size > MAX_EXPANDED:
                    raise ValueError(LIMIT)
                clean.writestr(name, data)
                if name.startswith(MEDIA):
                    images[name.removeprefix("word/")] = data
        if not {name.casefold() for name in REQUIRED} <= names:
            raise ValueError("This file is not a Word DOCX package.")
    except (BadZipFile, ParseError, UnicodeError, NotImplementedError, RuntimeError, EOFError, zlib.error) as error:
        raise ValueError("The DOCX could not be verified. Save a fresh, unencrypted DOCX and try again.") from error
    package.seek(0)
    return images, warnings, table_review, tables


def pandoc_output(program, arguments, source, limit, check):
    """Bound the pipe while allowing a cancelled or timed-out process to be reaped."""
    check()
    with subprocess.Popen(
        [program, "+RTS", "-M256m", "-K32m", "-N1", "-RTS", "--sandbox", "--quiet", *arguments],
        stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as child:
        output = []

        def capture():
            output.append(child.stdout.read(limit + 1))

        reader = Thread(target=capture)
        reader.start()
        try:
            while reader.is_alive():
                reader.join(timeout=0.05)
                check()
            if not output or len(output[0]) > limit:
                raise ValueError("Pandoc exceeded the conversion output limit. Split the document into smaller files.")
            while child.poll() is None:
                check()
                try:
                    child.wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    pass
            if child.returncode:
                raise ValueError("Pandoc could not finish within the conversion limits. Save a fresh DOCX or split large documents.")
            return output[0]
        finally:
            if child.poll() is None:
                child.kill()
            reader.join()


def prepare_markdown(ast, media, warnings):
    assets = {}
    meta = ast.get("meta", {})
    title = meta.get("title", {}).get("c", [])
    title = inline_text(title).strip() if isinstance(title, list) else ""
    if not title:
        title = next((inline_text(block["c"][2]).strip() for block in ast["blocks"]
                      if block["t"] == "Header"), "")
    ast["meta"] = {}
    for node in markdown_nodes(ast["blocks"]):
        if node["t"] not in ("Link", "Image"):
            continue
        attributes, label, target = node["c"]
        url = target[0]
        if node["t"] == "Link":
            if not safe_link(url):
                node.update(t="Span", c=[["", [], []], label])
                warnings.add("An unsupported hyperlink was removed. Check link destinations.")
            continue
        path = unquote(url)
        data = media.get(path)
        ext = PurePosixPath(path).suffix.lower().removeprefix(".")
        ext = "jpg" if ext == "jpeg" else ext
        if data is None or ext not in IMAGE_TYPES:
            node.update(t="Span", c=[["", [], []], label or [{"t": "Str", "c": "[Image omitted]"}]])
            warnings.add("An unsupported image was omitted. Use an embedded PNG, JPEG, GIF, WebP or SVG.")
            continue
        name = f"docx-{sha256(data).hexdigest()}.{ext}"
        if name not in assets:
            if len(assets) >= MAX_ASSETS:
                raise ValueError("The document contains more than 32 distinct images. Split it before importing.")
            assets[name] = asset_bytes(name, data)
        target[0] = f"assets/{name}"
        width = dict(attributes[2]).get("width", "")
        attributes[2] = []  # Let the asset retain its intrinsic aspect ratio.
        if match := WIDTH.fullmatch(width):
            amount, unit = float(match[1]), match[2] or "px"
            normalized = (f"{min(100, max(1, round(amount)))}%" if unit == "%"
                          else f"{min(10000, max(1, round(amount * PIXELS_PER_UNIT[unit])))}px")
            attributes[2].append(["width", normalized])
    return title[:200], assets


def convert_docx(path, filename, *, program, cancelled):
    deadline = monotonic() + MAX_SECONDS

    def check():
        if cancelled():
            raise ConversionCancelled
        if monotonic() >= deadline:
            raise ValueError("Conversion exceeded 60 seconds. Split the DOCX into smaller files.")

    for flatten_tables in (False, True):
        with TemporaryFile() as document:
            media, warnings, table_review, tables = package_media(path, document, check, flatten_tables=flatten_tables)
            raw = pandoc_output(program, ["--from=docx", "--to=json", "--track-changes=accept"], document, MAX_AST, check)
        try:
            ast = json.loads(raw)
            title, assets = prepare_markdown(ast, media, warnings)
            if tables and not tables_kept(ast, tables):
                continue
        except (json.JSONDecodeError, RecursionError) as error:
            raise ValueError("The DOCX produced invalid or overly complex content. Check its images and simplify the Word document.") from error
        with TemporaryFile() as source:
            modified = json.dumps(ast, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(modified) > MAX_AST:
                raise ValueError("The DOCX produced too much structured content. Split it into smaller files.")
            source.write(modified)
            source.seek(0)
            body = pandoc_output(program, ["--from=json", "--to=gfm+attributes-raw_html-yaml_metadata_block", "--wrap=none"],
                                 source, MAX_MARKDOWN, check)
        if not tables or not TABLE_PLACEHOLDER.search(body):
            break
    if not body.strip():
        raise ValueError("No convertible content was found in this DOCX.")
    metadata = {"title": title or filename.rsplit(".", 1)[0][:200]}
    edition = b"---\n" + json.dumps(metadata, ensure_ascii=False).encode("utf-8") + b"\n---\n" + body
    if len(edition) > MAX_MARKDOWN or len(edition) + sum(map(len, assets.values())) > MAX_EXPANDED:
        raise ValueError("The proposal exceeds the Markdown or 48 MiB output limit. Split the DOCX before importing.")
    return Source({"source.md": edition}, assets), sorted(warnings), table_review
