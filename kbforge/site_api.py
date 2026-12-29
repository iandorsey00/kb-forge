"""The versioned, published-only documentation feed in a static site."""

from hashlib import file_digest, sha256
from html.parser import HTMLParser
import json

HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
API_VERSION = 1
CATALOG_PATH = "api/v1/catalog.json"


class SearchText(HTMLParser):
    """Collect the visible prose and image descriptions from a rendered article."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == "img" and (alt := dict(attrs).get("alt")):
            self.parts.append(f" {alt} ")


def document_path(edition):
    return f"api/v1/articles/{edition['id']}/{edition['language']}.json"


def api_files(manifest):
    """List API paths after the caller has validated the manifest editions."""
    if manifest.get("api_version") == API_VERSION:
        yield CATALOG_PATH
        yield from (document_path(edition) for edition in manifest["editions"])


def json_bytes(value, *, compact=False):
    options = {"separators": (",", ":")} if compact else {"indent": 2}
    return (json.dumps(value, ensure_ascii=False, **options) + "\n").encode("utf-8")


def write_document(destination, edition, metadata, groups, readable):
    record = {
        key: edition[key]
        for key in ("id", "language", "title", "revision", "html", "pdf")
        if key in edition
    }
    record["groups"] = groups
    for key in ("description", "updated_on"):
        if isinstance(value := metadata.get(key), str) and value:
            record[key] = value
    document = {**record, "text": "".join(readable.parts).strip(),
                "sections": readable.sections, "body_sha256": readable.body_sha256}
    relative = document_path(edition)
    path = destination / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json_bytes(document, compact=True)
    path.write_bytes(data)
    return {
        **record,
        "document": relative,
        "sha256": sha256(data).hexdigest(),
    }


def write_catalog(destination, entries, release):
    path = destination / CATALOG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    catalog = {"version": API_VERSION, "articles": entries}
    if release and (release_id := release.get("release_id")):
        catalog["release_id"] = release_id
    path.write_bytes(json_bytes(catalog))


def verify_api(folder, manifest):
    """Use manifest paths only, after the release file allowlist check."""
    if manifest.get("api_version") != API_VERSION:
        return
    catalog = json.loads((folder / CATALOG_PATH).read_bytes())
    if (not isinstance(catalog, dict) or catalog.get("version") != API_VERSION
            or catalog.get("release_id") != manifest.get("release_id")
            or not isinstance(catalog.get("articles"), list)):
        raise ValueError("Invalid API catalog for this release.")
    expected = {document_path(edition): edition for edition in manifest["editions"]}
    for entry in catalog["articles"]:
        if (not isinstance(entry, dict) or not isinstance(entry.get("document"), str)
                or entry["document"] not in expected):
            raise ValueError("Unexpected or duplicate API document.")
        relative = entry["document"]
        edition = expected.pop(relative)
        if any(entry.get(key) != edition.get(key) for key in ("id", "language", "revision", "title", "html", "pdf")):
            raise ValueError(f"API catalog disagrees with the release manifest for {relative}.")
        with (folder / relative).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != entry.get("sha256"):
                raise ValueError(f"API document hash mismatch. Restore or rebuild {relative}.")
    if expected:
        raise ValueError("Incomplete API catalog. Restore or rebuild this release.")


def section_anchors(blocks):
    """Keep Pandoc's IDs, reserving fallbacks before emitting the contents links."""
    headers = []
    reserved = set()
    used = set()

    def visit(node):
        if isinstance(node, dict):
            if node.get("t") == "Header":
                _, attr, inlines = node["c"]
                headers.append(attr)
                reserved.add(attr[0])
                visit(inlines)
            else:
                visit(node.get("c"))
        elif isinstance(node, list):
            if (len(node) == 3 and isinstance(node[0], str)
                    and isinstance(node[1], list) and isinstance(node[2], list)):
                reserved.add(node[0])
                used.add(node[0])
                return
            for item in node:
                visit(item)

    visit(blocks)
    serial = 0

    def fallback():
        nonlocal serial
        while True:
            serial += 1
            candidate = f"kb-section-{serial}"
            if candidate not in reserved:
                return candidate

    for attr in headers:
        if not attr[0] or attr[0] in used:
            attr[0] = fallback()
        used.add(attr[0])
    return "kb-intro" if "kb-intro" not in reserved else fallback()


class ArticleText(SearchText):
    """Collect the legacy text and a non-overlapping outline in one HTML pass."""

    def __init__(self):
        super().__init__()
        self.sections = []
        self.images = []
        self._path = []
        self._lists = []
        self._chunks = []
        self._heading = False
        self._cell = False

    def extract(self, rendered, intro):
        self.body_sha256 = sha256(rendered.encode("utf-8")).hexdigest()
        self._begin(0, intro)
        self.feed(rendered)
        self.close()
        self._finish()

    def _begin(self, level, anchor):
        self._section = dict(id=anchor, anchor=anchor, level=level, heading="", heading_path=[])
        self._heading = bool(level)

    def _finish(self):
        text = "".join(self._chunks).strip()
        if text or self._section["level"]:
            self.sections.append({**self._section, "text": text})
        self._chunks.clear()

    def handle_data(self, data):
        super().handle_data(data)
        if not self._cell or data.strip():
            self._chunks.append(data)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag in HEADING_TAGS:
            self._finish()
            self._begin(int(tag[1]), dict(attrs)["id"])
        elif tag == "img":
            alt = (dict(attrs).get("alt") or "").strip()
            self.images.append(alt)
            if alt:
                self._chunks.append(f" {alt} ")
        elif tag in ("ol", "ul"):
            self._lists.append(int(dict(attrs).get("start", 1)) if tag == "ol" else None)
        elif tag == "li" and self._lists:
            self._chunks.append("  " * (len(self._lists) - 1))
            number = self._lists[-1]
            self._chunks.append("- " if number is None else f"{number}. ")
            if number is not None:
                self._lists[-1] += 1
        elif tag == "input" and dict(attrs).get("type") == "checkbox":
            self._chunks.append("[x] " if "checked" in dict(attrs) else "[ ] ")
        elif tag == "br":
            self._chunks.append("\n")
        elif tag in ("th", "td"):
            if self._cell:
                self._chunks.append(" | ")
            self._cell = False

    def handle_endtag(self, tag):
        if self._heading and tag in HEADING_TAGS:
            title = " ".join("".join(self._chunks).split())
            self._chunks.clear()
            level = self._section["level"]
            while self._path and self._path[-1][0] >= level:
                self._path.pop()
            self._path.append((level, title))
            self._section.update(heading=title, heading_path=[name for _, name in self._path])
            self._heading = False
        elif tag in ("ul", "ol"):
            self._lists.pop()
        elif tag in ("th", "td"):
            self._cell = True
        elif tag == "tr":
            self._cell = False
