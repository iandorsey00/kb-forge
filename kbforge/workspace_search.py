"""Loopback workspace adapter, incremental source preparation and signed locations."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
import hmac
from html import escape
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
from threading import Lock
from time import monotonic, perf_counter
from urllib.parse import urlencode

from . import search_projection as projection
from .chat import JSON
from .chat_reader import disconnected, eligible, encode
from .importing import filesystem_link
from .publishing import article_url, branded_article
from .repository import Repository, load_article

ROUTES = {"/search", "/search/read", "/search/original", "/search.js", "/search.css"}
POST = {"/search", "/search/read"}
INIT = Lock()
MAX_EDITION = 8 << 20
MAX_PENDING = 32


@dataclass(frozen=True)
class Access:
    root: Path
    key: str
    drafts: bool
    config: str


def digest(value):
    return sha256(encode(value)).hexdigest()


def access(handler):
    binding = os.getenv("KBFORGE_SEARCH_COLLECTION", "")
    key = os.getenv("KNOWLEDGE_REVIEW_KEY", "")
    repo = handler.repo
    if (os.getenv("KBFORGE_INTELLIGENT_SEARCH") != "1" or not repo or not Path(binding).is_absolute()
            or Path(binding).resolve() != repo.root or len(key) < 32
            or key in (os.getenv("KNOWLEDGE_PUBLISHED_KEY"), os.getenv("KNOWLEDGE_INDEX_KEY"))
            or not ip_address(handler.server.server_address[0]).is_loopback):
        return None
    return Access(repo.root, key, os.getenv("KBFORGE_CHAT_DRAFTS") == "1", digest(repo.config))


def check_access(handler, auth):
    if access(handler) != auth or digest(Repository(auth.root).config) != auth.config:
        raise PermissionError()


def stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def source(path, meta, body):
    return digest([path.stem, path.parent.name, meta, body])


def strings(value):
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


class Preparation:
    """Bounded process-local projection cache with independent Markdown and PDF queues."""

    def __init__(self):
        self.pools = {"markdown": ThreadPoolExecutor(2), "pdf": ThreadPoolExecutor(1)}
        self.records = OrderedDict()
        self.lock = Lock()

    @staticmethod
    def timed(func, args):
        from local_knowledge.diagnostics import elapsed

        start = perf_counter()
        return func(*args), elapsed(start)

    def get(self, kind, key, func, args):
        with self.lock:
            record = (kind, key)
            if record in self.records:
                future, started = self.records[record]
                if not future.done():
                    return None, "pending"
                self.records.move_to_end(record)
                try:
                    return future.result(), "ready"
                except Exception:
                    if monotonic() - started < 60:
                        return None, "unavailable"
                    del self.records[record]
            if sum(not future.done() for future, _ in self.records.values()) >= MAX_PENDING:
                return None, "pending"
            self.records[record] = self.pools[kind].submit(self.timed, func, args), monotonic()
            if len(self.records) > 1024:
                stale = next((k for k, (f, _) in self.records.items() if f.done()), None)
                if stale is not None:
                    del self.records[stale]
            return None, "pending"

    def close(self):
        for pool in self.pools.values():
            pool.shutdown(wait=False, cancel_futures=True)


class WorkspaceIndex:
    def __init__(self, semantic=False):
        self.preparation = Preparation()
        self.engine = None
        self.semantic_slot = Lock()
        if semantic:
            from local_knowledge import Engine
            from local_knowledge.__main__ import Ollama

            provider = Ollama()
            provider.timeout = min(provider.timeout, 4)
            self.engine = Engine(provider, pipeline="legacy", style="structured", expand=False)

    def snapshot(self, repo, drafts, *, cancelled=lambda: False):
        from local_knowledge.diagnostics import Cancelled

        settings = digest(repo.config)
        ocr = os.getenv("KBFORGE_CHAT_OCR", "")
        counts = dict(editions=0, markdown_pending=0, pdf_pending=0, unavailable=0, partial=0,
                      markdown_extraction_ms=0, pdf_extraction_ms=0)
        editions = []
        pdf_jobs = []
        for path, meta, body, error in repo.scan():
            if cancelled():
                raise Cancelled()
            if (error or not eligible(path, meta, path.stem, drafts)
                    or path.stem not in repo.config["languages"] or filesystem_link(path)
                    or filesystem_link(path.parent) or not isinstance(meta.get("title"), str)
                    or type(meta.get("revision")) is not int):
                continue
            proof = source(path, meta, body)
            doc = dict(id=meta["id"], title=meta["title"], language=path.stem, revision=meta["revision"],
                       status=meta["status"], products=strings(meta.get("products")),
                       categories=strings(meta.get("categories")) + [str(meta.get("type", ""))],
                       proof=proof, path=path, url=article_url(path), sections=[], passages=[])
            doc["passages"].append(dict(position=0, proof=proof, excerpt=doc["title"], heading="",
                                         kind="title", section_url=doc["url"]))
            counts["editions"] += 1
            editions.append(doc)
            scope = repo.root, drafts, settings, proof
            markdown, state = self.preparation.get("markdown", scope, projection.markdown,
                                                    (repo, path, meta, body)) if len(body) <= MAX_EDITION else (None, "unavailable")
            if markdown is not None:
                (passages, sections), ms = markdown
                counts["markdown_extraction_ms"] += ms
                doc["passages"].extend(passages)
                doc["sections"].extend(sections)
            elif state == "pending":
                counts["markdown_pending"] += 1
            else:
                counts["unavailable"] += 1
            try:
                if file := projection.attachment(repo, path, meta):
                    doc["attachment"] = file
                    doc["stamp"] = stamp(file)
                    pdf_jobs.append((doc, scope, file))
            except (OSError, ValueError):
                counts["unavailable"] += 1

        for doc, scope, file in pdf_jobs:
            if cancelled():
                raise Cancelled()
            state = "pending"
            if not counts["markdown_pending"]:
                value, state = self.preparation.get("pdf", (*scope, file, doc["stamp"], ocr), projection.pdf,
                                                    (repo.root, file, ocr))
                if value is not None and stamp(file) == doc["stamp"]:
                    (fingerprint, pages, coverage), ms = value
                    counts["pdf_extraction_ms"] += ms
                    doc["pdf_digest"] = fingerprint
                    counts["partial"] += coverage != "full"
                    for page, copy, scanned in pages:
                        url = doc["url"] + f"#pdf-page-{page}"
                        label = f"PDF · {page}"
                        doc["sections"].append(dict(text=copy, heading=f"PDF page {page}" + (" (OCR)" if scanned else ""), url=url))
                        segments = re.split(r"\n[ \t]*\n", copy) if len(copy) > 720 else [copy]
                        for segment in segments:
                            if segment.strip():
                                doc["passages"].append(dict(position=-page, proof=fingerprint, excerpt=segment.strip(),
                                    heading=label, section_url=url, kind="pdf", ocr=scanned, partial=coverage != "full"))
                elif state == "ready":
                    state = "pending"
            counts["pdf_pending"] += state == "pending"
            counts["unavailable"] += state == "unavailable"
        return editions, counts


def index(handler):
    with INIT:
        if not hasattr(handler.server, "intelligent_search_index"):
            handler.server.intelligent_search_index = WorkspaceIndex(os.getenv("KBFORGE_SEARCH_SEMANTIC") == "1")
        return handler.server.intelligent_search_index


def token(handler, auth, doc, position, proof, fallback=None):
    payload = [1, doc["id"], doc["language"], doc["proof"], position, proof, fallback]
    value = urlsafe_b64encode(encode(payload)).decode().rstrip("=")
    signature = sign(handler, auth, value)
    return value + "." + signature


def sign(handler, auth, value):
    scope = [str(auth.root), auth.config, handler.token, auth.drafts, value]
    return hmac.digest(auth.key.encode(), encode(scope), "sha256").hex()


def decode(handler, auth, locator):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,800}\.[a-f0-9]{64}", locator):
        raise ValueError()
    payload, signature = locator.split(".")
    if not hmac.compare_digest(signature, sign(handler, auth, payload)):
        raise PermissionError()
    version, identifier, language, edition, position, proof, fallback = json.loads(urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    if version != 1:
        raise ValueError()
    return identifier, language, edition, position, proof, fallback


def current_article(repo, auth, identifier, language, proof):
    path = repo.article_path(identifier, language)
    if filesystem_link(path) or filesystem_link(path.parent):
        raise PermissionError()
    meta, body = load_article(path)
    if (language not in repo.config["languages"] or not eligible(path, meta, language, auth.drafts)
            or source(path, meta, body) != proof):
        raise PermissionError()
    return path, meta, body


def pdf_url(handler, auth, doc, page, proof):
    value = token(handler, auth, doc, -page, proof)
    return "/search/original?" + urlencode({"location": value}) + (f"#page={page}" if page else "")


def results(handler, auth, fields):
    from local_knowledge.diagnostics import Cancelled, elapsed
    from local_knowledge.search import SearchRequest, search

    request = SearchRequest(fields.get("q", ""), fields.get("language", ""), fields.get("status", ""),
                            fields.get("product", ""), fields.get("category", ""), fields.get("mode", "hybrid"),
                            int(fields.get("page", "1")))
    service = index(handler)
    cancelled = lambda: disconnected(handler.connection)
    start = perf_counter()
    editions, coverage = service.snapshot(handler.repo, auth.drafts, cancelled=cancelled)
    snapshot_ms = elapsed(start)
    want_semantic = os.getenv("KBFORGE_SEARCH_SEMANTIC") == "1" and request.mode == "hybrid"
    semantic = want_semantic and service.engine is not None and service.semantic_slot.acquire(blocking=False)
    try:
        found = search(request, editions, service.engine if semantic else None, collection=str(auth.root),
                       legacy_cache=os.getenv("KNOWLEDGE_CACHE"), cancelled=cancelled)
    finally:
        if semantic:
            service.semantic_slot.release()
    checked = perf_counter()
    ready = []
    for result in found["results"]:
        if cancelled():
            raise Cancelled()
        doc = result["edition"]
        try:
            path, meta, _ = current_article(handler.repo, auth, doc["id"], doc["language"], doc["proof"])
            original = projection.attachment(handler.repo, path, meta)
            attachment_digest = projection.chat_feed.pdf_digest(original).hex() if original else ""
        except (OSError, ValueError, PermissionError):
            # Missing/damaged PDFs should not conceal a verified Markdown edition.
            try:
                current_article(handler.repo, auth, doc["id"], doc["language"], doc["proof"])
            except (OSError, ValueError, PermissionError):
                continue
            attachment_digest = ""
        passages = []
        for hit in result["passages"]:
            page = -hit["position"] if hit["kind"] == "pdf" else None
            if page and hit["proof"] != attachment_digest:
                continue
            excerpt = hit["excerpt"]
            # Show the complete block or withhold it. Avoid cutting qualifiers.
            if len(excerpt) > 720:
                excerpt = ""
            passages.append(dict(heading=hit["heading"], excerpt=excerpt, kind=hit["kind"],
                signal=hit["signal"], matches=hit["matches"], page=page, ocr=hit.get("ocr", False),
                partial=hit.get("partial", False), columns=hit.get("columns"), number=hit.get("number"), omitted=not excerpt,
                location=None if page else token(handler, auth, doc, hit["position"], hit["proof"], hit.get("fallback")),
                pdf=pdf_url(handler, auth, doc, page, attachment_digest) if page else None))
        if not passages:
            continue
        details = {key: doc[key] for key in ("id", "title", "language", "revision", "status", "products")}
        details.update(applicability=result["applicability"], passages=passages,
                       article=token(handler, auth, doc, 0, doc["proof"]),
                       pdf=pdf_url(handler, auth, doc, 0, attachment_digest) if attachment_digest else None)
        ready.append(details)
    check_access(handler, auth)
    reply = dict(results=ready, total=found["total"], coverage=coverage,
                 mode="busy" if want_semantic and not semantic else found["mode"],
                 timing=dict(snapshot_ms=snapshot_ms, revalidation_ms=elapsed(checked)))
    handler.send_content(json.dumps(reply), content_type=JSON)


def read(handler, auth, fields):
    locations = json.loads(fields["locations"])
    if not isinstance(locations, list) or not 1 <= len(locations) <= 8:
        raise ValueError()
    identifier, language, edition, _, _, _ = decode(handler, auth, locations[0])
    path, meta, body = current_article(handler.repo, auth, identifier, language, edition)
    raw_pdf = fields.get("pdf", "")
    if raw_pdf:
        pdf_id, pdf_lang, pdf_edition, page, _, _ = decode(handler, auth, raw_pdf)
        if (pdf_id, pdf_lang, pdf_edition, page) != (identifier, language, edition, 0):
            raise ValueError()
    link = "/search/original?" + urlencode({"location": raw_pdf}) if raw_pdf else None
    html, toc, _, projected = projection.render(handler.repo, path, meta, body, link)
    by_position = {b.position: b for b in projected.blocks}
    verified = []
    resolved = []
    for locator in locations:
        sid, lang, version, position, proof, fallback = decode(handler, auth, locator)
        if (sid, lang, version) != (identifier, language, edition) or position < 0:
            raise ValueError()
        block = by_position.get(position)
        if position == 0 and proof == edition or block and block.proof == proof:
            verified.append(position)
            resolved.append(dict(position=position, exact=True))
        else:
            section = by_position.get(fallback[0]) if fallback else None
            if section is not None and section.proof == fallback[1]:
                verified.append(section.position)
            else:
                section = None
            resolved.append(dict(position=section.position if section else None, exact=False))
    rendered = branded_article(handler.repo, path, article=(meta, body), rendered=projected.mark(html, verified),
                               contents=toc, original_link=link, include_original_preview=False)
    current_article(handler.repo, auth, identifier, language, edition)
    check_access(handler, auth)
    handler.send_content(json.dumps(dict(html=rendered, positions=resolved,
                                         url=article_url(path))), content_type=JSON)


def original(handler, auth, fields):
    identifier, language, edition, position, proof, _ = decode(handler, auth, fields["location"])
    path, meta, _ = current_article(handler.repo, auth, identifier, language, edition)
    file = projection.attachment(handler.repo, path, meta)
    if not file or position > 0:
        raise ValueError()
    with file.open("rb") as stream:
        data = stream.read((64 << 20) + 1)
    if len(data) > (64 << 20) or sha256(data).hexdigest() != proof:
        raise PermissionError()
    current_article(handler.repo, auth, identifier, language, edition)
    check_access(handler, auth)
    handler.send_content(data, content_type="application/pdf", disposition="inline")


def page(handler, auth):
    options = "".join(f'<option>{escape(lang)}</option>' for lang in handler.repo.config["languages"])
    scope = "review" if auth.drafts else "published"
    template = Path(__file__).with_name("search.html").read_text(encoding="utf-8")
    from string import Template

    handler.page("Intelligent Search", Template(template).substitute(
        languages=options, token=handler.form_token(), scope=scope,
        semantic="1" if os.getenv("KBFORGE_SEARCH_SEMANTIC") == "1" else "0"), publication=True)


def workspace(handler, method, route, fields):
    auth = access(handler)
    if auth is None:
        return handler.send_content("", 404)
    try:
        from local_knowledge.diagnostics import Cancelled
    except ModuleNotFoundError:
        return handler.send_content("{}", 503, JSON)
    try:
        if method == "GET" and route in ("/search.js", "/search.css"):
            content_type = "text/javascript" if route.endswith(".js") else "text/css"
            return handler.send_content(Path(__file__).with_name(route[1:]).read_bytes(), content_type=content_type)
        if method == "GET" and route == "/search":
            return page(handler, auth)
        if method == "GET" and route == "/search/original":
            return original(handler, auth, fields)
        if method == "POST" and route == "/search":
            return results(handler, auth, fields)
        if method == "POST" and route == "/search/read":
            return read(handler, auth, fields)
    except (Cancelled, ConnectionAbortedError):
        return
    except (PermissionError, FileNotFoundError):
        return handler.send_content("{}", 409, JSON)
    except (ValueError, TypeError, LookupError, OSError, RecursionError):
        return handler.send_content("{}", 400, JSON)
    handler.send_content("", 404)
