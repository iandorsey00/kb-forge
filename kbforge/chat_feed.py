"""Build a request-scoped snapshot from an already authorized KB Forge source."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from functools import lru_cache
from hashlib import file_digest, sha256
import json
import os
from urllib.parse import quote

from .documentary import Outline
from .pdf_import import extract_pdf
from .presentation import original_pdf, presentation
from .publishing import article_url, contents_options, render_body_parts
from .reader import published_file
from .repository import Repository
from .site_api import ArticleText, CATALOG_PATH, document_path


def pdf_digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").digest()


@lru_cache(maxsize=128)
def pdf_pages(scope, path, digest, language):
    result = extract_pdf(path, path.name, cancelled=lambda: False, ocr_language=language)
    # A path may change during a long external conversion. Never store
    # extracted text against a different input digest.
    if pdf_digest(path) != digest:
        raise OSError("Original changed during extraction")
    return result.pages, result.coverage


@lru_cache(maxsize=128)
def pdf_attempt(scope, path, digest, language, minute):
    # Retry failed conversions next minute or immediately after input
    # changes. Successful extractions live in the digest-keyed cache.
    try:
        return pdf_pages(scope, path, digest, language)
    except ValueError:
        return None


def append_pdf(doc, scope, path, url, warnings, pending=None):
    ocr = os.getenv("KBFORGE_CHAT_OCR", "")
    try:
        digest = pending.result() if pending else pdf_digest(path)
        doc["attachment_digest"] = digest.hex()
        minute = int(monotonic() // 60)
        result = pdf_attempt(scope, path, digest, ocr, minute)
        if result is None and ocr:
            result = pdf_attempt(scope, path, digest, "", minute)
            warnings.append(f"{doc['id']} OCR unavailable.")
        if result is None:
            raise ValueError("PDF unavailable")
        pages, coverage = result
        for page, text, scanned in pages:
            label = f"PDF page {page}" + (" (OCR)" if scanned else "")
            doc["sections"].append(dict(text=text, heading=label, url=f"{url}#page={page}"))
        if coverage != "full":
            warnings.append(f"{doc['id']} PDF coverage is {coverage}. Check the original.")
    except (ValueError, OSError):
        warnings.append(f"{doc['id']} PDF extraction failed. Check local PDF tools and limits.")


def document(meta, sections, url, status):
    return dict(id=meta["id"], language=meta["language"], revision=meta["revision"],
                title=meta["title"], status=status,
                sections=[dict(text=s["text"], heading=" / ".join(s["heading_path"]),
                               url=url + "#" + quote(s["anchor"])) for s in sections])


@lru_cache(maxsize=1024)
def rendered(root, path, body, options):
    repo = Repository(root)
    readable = ArticleText()
    render_body_parts(repo, path, body, article_url, knowledge=readable,
                      text_only=True, **dict(options))
    return readable.sections


@lru_cache(maxsize=32)
def outline(root, path, body, options):
    readable = Outline()
    render_body_parts(Repository(root), path, body, article_url, knowledge=readable,
                      text_only=True, **dict(options))
    return readable.sections, readable.spans


def review(repo, language, drafts, warnings, *, structured=False, records=None):
    """Read and authorize every file on both passes. Only hashes run concurrently."""
    pending = deque()
    def finish(item):
        doc, attachment, url, future = item
        if attachment:
            first = len(doc["sections"])
            before = len(warnings)
            append_pdf(doc, "review", attachment, url, warnings, future)
            if "spans" in doc:
                doc["pdf_complete"] = before == len(warnings)
                for section in doc["sections"][first:]:
                    label = section["heading"]
                    doc["spans"].append(dict(**section, kind="pdf", path=[label], anchors=[label],
                        anchor=label, location=len(doc["spans"]) + 1, refs=[],
                        issues=["ocr"] if "(OCR)" in label else [], page=int(label.split()[2])))
        return doc

    with ThreadPoolExecutor(max_workers=4) as pool:
        for doc, attachment, url in review_editions(repo, language, drafts, warnings, structured, records):
            future = pool.submit(pdf_digest, attachment) if attachment else None
            pending.append((doc, attachment, url, future))
            if len(pending) >= 8:
                yield finish(pending.popleft())
        while pending:
            yield finish(pending.popleft())


def review_editions(repo, language, drafts, warnings, structured=False, records=None):
    allowed = ("published", "draft") if drafts else ("published",)
    for path, meta, body, error in (repo.scan() if records is None else records):
        if (error or path.stem != language or meta.get("status") not in allowed
                or meta.get("language") != language or meta.get("id") != path.parent.name):
            continue
        try:
            template = presentation(repo, meta)
            options = contents_options(repo, template)
            options["hide_generated_captions"] = template.get("presentation", "article") != "article"
            detailed = structured is True or structured == meta["id"]
            args = (repo.root, path, body, tuple(options.items()))
            if detailed:
                sections, spans = outline(*args)
            else:
                sections = rendered(*args)
            doc = document(meta, sections, article_url(path), meta["status"])
            doc["products"] = meta.get("products", [])
            if detailed:
                doc.update(body=body, url=article_url(path), spans=list(spans))
        except (ValueError, KeyError, OSError):
            warnings.append(f"{path.parent.name} could not be rendered.")
            continue
        try:
            attachment = original_pdf(repo, path, meta)
        except (ValueError, OSError):
            attachment = None
            warnings.append(f"{path.parent.name} original PDF unavailable.")
        yield doc, attachment, article_url(path, "pdf") if attachment else None


def catalog(site):
    folder, names = site.current()

    def checked(name):
        if name not in names:
            raise ValueError("API file unavailable")
        return published_file(folder, name)

    data = json.loads(checked(CATALOG_PATH).read_bytes())
    if data["version"] != 1:
        raise ValueError("Unsupported catalog")
    return checked, data["articles"]


def published(site, language, warnings):
    checked, entries = catalog(site)
    for entry in entries:
        if entry["language"] != language:
            continue
        raw = checked(document_path(entry)).read_bytes()
        if sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError("Stale catalog")
        detail = json.loads(raw)
        if any(record.get("status", "published") != "published" for record in (entry, detail)):
            raise ValueError("Invalid publication status")
        if any(detail[key] != entry[key] for key in ("language", "id", "revision", "html")):
            raise ValueError("Inconsistent edition")
        checked(entry["html"])
        sections = detail.get("sections") or [dict(text=detail["text"], heading_path=[], anchor="")]
        doc = document(entry, sections, "/" + entry["html"], "published")
        doc["products"] = detail.get("groups", {}).get("products", [])
        if entry.get("pdf"):
            append_pdf(doc, "published", checked(entry["pdf"]), "/" + entry["pdf"], warnings)
        yield doc
