"""Read local XLSX link columns and match PDFs without opening hyperlink targets."""

from collections import defaultdict
from contextlib import contextmanager
import os
from pathlib import Path, PurePosixPath
import re
from stat import S_IFDIR, S_IFMT, S_IFREG
from unicodedata import normalize
from urllib.parse import parse_qs, unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from .collection_restore import restore_folder_name
from .importing import MAX_EXPANDED, MAX_SOURCE, digest, filesystem_link
from .source_catalog import open_original
from .transfer import MAX_ARCHIVE, MAX_ENTRIES

MAX_ROWS = 1000
MAX_ROOTS = 8
CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
COLUMN = re.compile(r"[A-Z]{1,3}")
FORMULA = re.compile(r'(?i)^HYPERLINK\(\s*"((?:""|[^"])*)"(?:\s*[,;].*)?\)$')
SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DOC_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PACKAGE_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def folded(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def local_path(value):
    path = Path(value).expanduser()
    if not value or filesystem_link(path):
        raise ValueError("Choose an existing unlinked local path.")
    return path.resolve(strict=True)


@contextmanager
def bounded_zip(path, *, workbook=False):
    limit = MAX_SOURCE if workbook else MAX_ARCHIVE
    if not path.is_file() or filesystem_link(path) or not 0 < path.stat().st_size <= limit:
        raise ValueError("Choose a regular XLSX or ZIP within the import size limit.")
    total, members, spellings, parents = 0, {}, {}, set()
    try:
        with ZipFile(path) as archive:
            if not 1 <= len(archive.infolist()) <= MAX_ENTRIES:
                raise ValueError("The archive has too many entries or is empty.")
            for item in archive.infolist():
                name = item.filename.removesuffix("/")
                if (item.orig_filename != item.filename or item.flag_bits & 1 or item.external_attr & 0x400
                        or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                        or S_IFMT(item.external_attr >> 16) not in (0, S_IFDIR if item.is_dir() else S_IFREG)
                        or item.is_dir() and item.file_size):
                    raise ValueError("The archive contains an encrypted, linked or unsupported entry.")
                parts = tuple(restore_folder_name(part) for part in name.split("/"))
                for length in range(1, len(parts) + 1):
                    spelling = parts[:length]
                    key = tuple(normalize("NFC", part).casefold() for part in spelling)
                    if spellings.setdefault(key, spelling) != spelling:
                        raise ValueError("The archive contains conflicting paths.")
                    if length < len(parts):
                        parents.add("/".join(spelling))
                total += item.file_size
                if name in members or total > (MAX_EXPANDED if workbook else MAX_ARCHIVE):
                    raise ValueError("The archive contains duplicate entries or exceeds its expanded size limit.")
                members[name] = item
            if any(not members[parent].is_dir() for parent in parents & members.keys()):
                raise ValueError("An archive file conflicts with a directory.")
            yield archive, members
    except (BadZipFile, EOFError, NotImplementedError, RuntimeError) as error:
        raise ValueError("The XLSX or ZIP could not be read.") from error


def xml(archive, members, name, *, optional=False):
    if name not in members:
        if optional:
            return ET.Element("empty")
        raise ValueError("The workbook is missing a required XLSX part.")
    try:
        text = archive.read(members[name]).decode("utf-8-sig")
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            raise ValueError("Workbook XML declarations for external data are unsupported.")
        return ET.fromstring(text)
    except (ET.ParseError, UnicodeError) as error:
        raise ValueError("The workbook contains unreadable XML.") from error


def relationships(archive, members, name, kind, *, optional=False):
    values = {}
    for item in xml(archive, members, name, optional=optional).findall(PACKAGE_REL + "Relationship"):
        if not item.get("Type", "").endswith("/" + kind):
            continue
        key, value = item.get("Id"), item.get("Target")
        if not key or not value or key in values or len(value) > 4096:
            raise ValueError("The workbook contains an invalid or duplicate relationship.")
        values[key] = (value, item.get("TargetMode") == "External")
    return values


def cell_text(cell, strings):
    kind = cell.get("t")
    if kind == "inlineStr":
        return "".join(node.text or "" for node in cell.iter(SHEET + "t"))
    value = cell.findtext(SHEET + "v", "")
    if kind == "s":
        if not value.isascii() or not value.isdecimal() or len(value) > 8 or int(value) >= len(strings):
            raise ValueError("The workbook contains an invalid shared string reference.")
        return strings[int(value)]
    return value


def read_workbook(path, worksheet, link_column, title_column, first_row):
    if path.suffix.lower() != ".xlsx" or not COLUMN.fullmatch(link_column) or (
        title_column and not COLUMN.fullmatch(title_column)
    ) or not 1 <= first_row <= 1048576:
        raise ValueError("Choose an XLSX file, valid Excel column letters and a starting row.")
    with bounded_zip(path, workbook=True) as (archive, members):
        book = xml(archive, members, "xl/workbook.xml")
        sheets = book.findall(f"{SHEET}sheets/{SHEET}sheet")
        matches = [sheet for sheet in sheets if not worksheet or sheet.get("name") == worksheet]
        if not matches or worksheet and len(matches) != 1:
            raise ValueError("Choose an existing worksheet.")
        sheet = matches[0]
        rels = relationships(archive, members, "xl/_rels/workbook.xml.rels", "worksheet")
        part, external = rels.get(sheet.get(DOC_REL + "id"), ("", True))
        part = part.lstrip("/") if part.startswith("/") else "xl/" + part
        if external or not re.fullmatch(r"xl/worksheets/[\w.-]+\.xml", part):
            raise ValueError("Choose a worksheet stored in the workbook.")
        file = PurePosixPath(part)
        hyperlinks = relationships(archive, members, str(file.parent / "_rels" / (file.name + ".rels")),
                                   "hyperlink", optional=True)
        data = xml(archive, members, part)
        links = {}
        for item in data.findall(f"{SHEET}hyperlinks/{SHEET}hyperlink"):
            ref = item.get("ref", "")
            target = hyperlinks.get(item.get(DOC_REL + "id"), ("", False))[0]
            if CELL.fullmatch(ref) and target:
                if ref in links:
                    raise ValueError("A workbook cell contains conflicting hyperlinks.")
                links[ref] = target
        strings = ["".join(node.text or "" for node in item.iter(SHEET + "t"))
                   for item in xml(archive, members, "xl/sharedStrings.xml", optional=True).findall(SHEET + "si")]
        titles, rows, seen = {}, [], set()
        for cell in data.iter(SHEET + "c"):
            ref = cell.get("r", "")
            match = CELL.fullmatch(ref)
            if not match or match[1] not in {link_column, title_column} or int(match[2]) < first_row:
                continue
            if ref in seen:
                raise ValueError("The workbook contains duplicate selected cells.")
            seen.add(ref)
            text = cell_text(cell, strings).strip()
            if match[1] == title_column and text:
                titles[match[2]] = text[:200]
            if match[1] == link_column:
                formula = cell.findtext(SHEET + "f", "")
                literal = FORMULA.fullmatch(formula)
                target = links.get(ref) or (literal[1].replace('""', '"') if literal else ("" if formula else text))
                if target or formula:
                    if len(target) > 4096 or len(rows) >= MAX_ROWS:
                        raise ValueError("The selected worksheet exceeds the link or row limit.")
                    rows.append((ref, match[2], target))
        for ref, target in links.items():
            if ref not in seen and ref.startswith(link_column) and (match := CELL.fullmatch(ref))[1] == link_column:
                if int(match[2]) >= first_row:
                    rows.append((ref, match[2], target))
        if not rows or len(rows) > MAX_ROWS:
            raise ValueError("Choose a link column with 1 to 1,000 document rows.")
        name = sheet.attrib["name"]
        return [{"key": digest([name, ref]), "sheet": name, "cell": ref, "target": target, "title": titles.get(row, "")}
                for ref, row, target in sorted(rows, key=lambda value: int(value[1]))]


def enumerate_pdfs(roots):
    candidates = {}
    inspected = 0
    if not 1 <= len(roots) <= MAX_ROOTS or len(set(roots)) != len(roots):
        raise ValueError("Choose one to eight distinct local source directories or ZIPs.")
    for index, root in enumerate(roots):
        def add(name, size, stamp):
            if PurePosixPath(name).suffix.casefold() == ".pdf":
                key = digest([index, name])
                candidates[key] = {"root": index, "name": name, "size": size, "stamp": stamp}

        if root.is_dir():
            for folder, directories, files in os.walk(root, followlinks=False):
                inspected += len(directories) + len(files)
                if inspected > MAX_ENTRIES:
                    raise ValueError("The selected source folders contain too many files.")
                parent = Path(folder)
                directories[:] = sorted(name for name in directories if not filesystem_link(parent / name))
                for name in sorted(files):
                    path = parent / name
                    if path.suffix.casefold() == ".pdf" and not filesystem_link(path) and path.is_file():
                        stat = path.stat()
                        add(path.relative_to(root).as_posix(), stat.st_size, stat.st_mtime_ns)
        elif root.suffix.casefold() == ".zip":
            with bounded_zip(root) as (_, members):
                inspected += len(members)
                if inspected > MAX_ENTRIES:
                    raise ValueError("The selected source folders and ZIPs contain too many files.")
                for name, item in members.items():
                    if not item.is_dir():
                        add(name, item.file_size, item.CRC)
        else:
            raise ValueError("Choose a local PDF directory or downloaded ZIP.")
    return candidates


def link_parts(target):
    try:
        link = urlsplit(target.replace("\\", "/"))
        source = parse_qs(link.query, max_num_fields=50).get("id", [link.path])[0]
    except ValueError:
        return ()
    parts = tuple(folded(part) for part in unquote(source).replace("\\", "/").split("/") if part)
    return parts if parts and not {".", ".."}.intersection(parts) else ()


def match_rows(rows, candidates):
    paths, exact = defaultdict(set), defaultdict(set)
    for key, item in candidates.items():
        parts = tuple(map(folded, item["name"].split("/")))
        exact[parts].add(key)
        for base in range(len(parts)):
            paths[parts[base:]].add(key)
    for row in rows:
        parts = link_parts(row["target"])
        # Longest shared suffix wins. Compare directories before basename-only fallback.
        for start in range(len(parts)):
            tail = parts[start:]
            if matches := ((exact.get(tail) if len(tail) > 1 else None) or paths.get(tail)):
                break
        else:
            matches = set()
        selected = next(iter(matches)) if len(matches) == 1 else ""
        state = "ambiguous" if matches else "missing"
        if selected:
            state = "matched" if 0 < candidates[selected]["size"] <= MAX_SOURCE else "oversized"
        row.update(state=state, matches=sorted(matches), selected=selected)
    return rows


@contextmanager
def candidate_stream(roots, item):
    root = Path(roots[item["root"]])
    if root.is_dir():
        with open_original(root, item["name"]) as (stream, stat):
            if (stat.st_size, stat.st_mtime_ns) != (item["size"], item["stamp"]):
                raise ValueError("The selected local PDF changed. Preview the sources again.")
            yield stream
    else:
        with bounded_zip(root) as (archive, members):
            member = members.get(item["name"])
            if member is None or (member.file_size, member.CRC) != (item["size"], item["stamp"]):
                raise ValueError("The selected ZIP entry changed. Preview the sources again.")
            with archive.open(member) as stream:
                yield stream
