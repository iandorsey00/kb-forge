"""Read and mark edition-local locations in the workspace's Pandoc HTML."""
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import quote

from . import chat_feed
from .presentation import original_pdf, presentation
from .publishing import article_url, contents_options, render_body_parts
from .site_api import ArticleText, HEADING_TAGS

BLOCKS = set(HEADING_TAGS) | {"p", "li", "pre", "tr", "dt", "dd", "figcaption"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


@dataclass
class Block:
    tag: str
    position: int
    offset: int
    anchor: str
    heading: str
    text: str
    table: int = 0
    number: int | None = None

    @property
    def proof(self):
        return sha256(repr((self.tag, self.anchor, self.heading, self.number, self.text)).encode()).hexdigest()


class Projection(HTMLParser):
    def __init__(self, rendered, intro=""):
        super().__init__(convert_charrefs=True)
        self.offsets = [0]
        for line in rendered.splitlines(keepends=True):
            self.offsets.append(self.offsets[-1] + len(line))
        self.blocks = []
        self.stack = []
        self.headings = []
        self.anchor = intro
        self.table_id = 0
        self.tables = []
        self.lists = []
        self.headers = {}
        self.complex_tables = set()
        self.feed(rendered)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.handle_data("\n")
        if tag in VOID:
            return
        if tag in ("ul", "ol"):
            self.lists.append(int(dict(attrs).get("start", 1)) if tag == "ol" else None)
        if tag == "table":
            self.table_id += 1
            self.tables.append(self.table_id)
        parent = self.stack[-1][1] if self.stack else None
        block = parent
        if tag in BLOCKS and (parent is None or parent.tag != "tr"):
            line, col = self.getpos()
            anchor = dict(attrs).get("id") if tag in HEADING_TAGS else self.anchor
            block = Block(tag, len(self.blocks) + 1, self.offsets[line - 1] + col, anchor or "",
                          " / ".join(name for _, name in self.headings), "")
            if tag == "li" and self.lists and self.lists[-1] is not None:
                block.number = self.lists[-1]
                self.lists[-1] += 1
            if tag == "tr" and self.tables:
                block.table = self.tables[-1]
                if any(name == "thead" for name, _ in self.stack):
                    self.headers.setdefault(block.table, []).append(block)
            self.blocks.append(block)
        elif tag in ("th", "td") and parent is not None and parent.tag == "tr":
            if any(key in ("rowspan", "colspan") and value != "1" for key, value in attrs):
                self.complex_tables.add(parent.table)
            if parent.text.strip():
                parent.text = parent.text.rstrip() + " | "
        self.stack.append((tag, block))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.stack and self.stack[-1][1] is not None:
            self.stack[-1][1].text += data

    def handle_endtag(self, tag):
        if tag in ("ul", "ol") and self.lists:
            self.lists.pop()
        if tag == "table" and self.tables:
            self.tables.pop()
        while self.stack:
            name, block = self.stack.pop()
            if name == tag:
                if block is not None and block.tag == tag and tag in HEADING_TAGS:
                    level = int(tag[1])
                    while self.headings and self.headings[-1][0] >= level:
                        self.headings.pop()
                    self.headings.append((level, " ".join(block.text.split())))
                    self.anchor = block.anchor
                    block.heading = " / ".join(name for _, name in self.headings)
                break

    def mark(self, rendered, positions):
        for block in reversed(self.blocks):
            if block.position in positions:
                end = block.offset + 1 + len(block.tag)
                rendered = rendered[:end] + f' data-kb-search-hit="{block.position}"' + rendered[end:]
        return rendered


def render(repo, path, meta, body, attachment_url=None):
    template = presentation(repo, meta)
    original = template.get("presentation") == "original-pdf"
    readable = ArticleText()
    html, toc = render_body_parts(
        repo, path, body, article_url, hide_generated_captions=template.get("presentation", "article") != "article",
        attachment_name=meta.get("original_pdf") if original else None,
        attachment_url=attachment_url or article_url(path, "pdf"), knowledge=readable,
        **contents_options(repo, template),
    )
    intro = next((section["anchor"] for section in readable.sections if not section["level"]), "")
    return html, toc, readable, Projection(html, intro)


def markdown(repo, path, meta, body):
    _, _, readable, projected = render(repo, path, meta, body)
    url = article_url(path)
    sections = chat_feed.document(meta, readable.sections, url, meta["status"])["sections"]
    passages = [
        dict(heading=b.heading, excerpt=b.text.strip(), position=b.position, proof=b.proof,
             number=b.number, kind="heading" if b.tag in HEADING_TAGS else "table" if b.tag == "tr" else "block",
             section_url=url + "#" + quote(b.anchor))
        for b in projected.blocks if b.text.strip()
    ]
    headings = {block.anchor: block for block in projected.blocks
                if block.tag in HEADING_TAGS and block.anchor}
    for item, block in zip(passages, (b for b in projected.blocks if b.text.strip()), strict=True):
        heading = headings.get(block.anchor)
        if heading:
            item["fallback"] = (heading.position, heading.proof)
        cols = projected.headers.get(block.table, [])
        if (block.table not in projected.complex_tables and len(cols) == 1 and cols[0] != block
                and cols[0].text.count(" | ") == block.text.count(" | ")):
            item["columns"] = cols[0].text.strip()
    # Intro text has no heading to emphasize for a semantic-only result.
    for part in passages:
        if part["section_url"].endswith("#"):
            part["section_url"] = url
    return passages, sections


def attachment(repo, path, meta):
    name = meta.get("original_pdf")
    if not name:
        return None
    return original_pdf(repo, path, meta)


def pdf(root, file, ocr):
    digest = chat_feed.pdf_digest(file)
    minute = int(monotonic() // 60)
    result = chat_feed.pdf_attempt(("workspace-search", root), file, digest, ocr, minute)
    if result is None and ocr:
        result = chat_feed.pdf_attempt(("workspace-search", root), file, digest, "", minute)
    if result is None:
        raise ValueError("PDF extraction unavailable")
    pages, coverage = result
    return digest.hex(), pages, "partial" if ocr and not any(p[2] for p in pages) and coverage != "full" else coverage
