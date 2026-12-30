"""Build a request-scoped snapshot from an already authorized KB Forge source."""
from functools import lru_cache
from hashlib import file_digest, sha256
import json
import os
from urllib.parse import quote

from .pdf_import import extract_pdf
from .presentation import original_pdf, presentation
from .publishing import article_url, contents_options, render_body_parts
from .reader import published_file
from .repository import Repository
from .site_api import ArticleText, CATALOG_PATH, document_path


@lru_cache(maxsize=128)
def pdf_pages(scope, path, digest, language):
    result = extract_pdf(path, path.name, cancelled=lambda: False, ocr_language=language)
    return result.pages, result.coverage


def append_pdf(doc, scope, path, url, warnings):
    ocr = os.getenv("KBFORGE_CHAT_OCR", "")
    try:
        with path.open("rb") as stream:
            digest = file_digest(stream, "sha256").digest()
        try:
            pages, coverage = pdf_pages(scope, path, digest, ocr)
        except ValueError:
            if not ocr:
                raise
            pages, coverage = pdf_pages(scope, path, digest, "")
            warnings.append(f"{doc['id']} OCR unavailable.")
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


def review(repo, language, drafts, warnings):
    allowed = ("published", "draft") if drafts else ("published",)
    for path, meta, body, error in repo.scan():
        if (error or path.stem != language or meta.get("status") not in allowed
                or meta.get("language") != language or meta.get("id") != path.parent.name):
            continue
        try:
            template = presentation(repo, meta)
            options = contents_options(repo, template)
            options["hide_generated_captions"] = template.get("presentation", "article") != "article"
            sections = rendered(repo.root, path, body, tuple(options.items()))
            doc = document(meta, sections, article_url(path), meta["status"])
            doc["products"] = meta.get("products", [])
        except (ValueError, KeyError, OSError):
            warnings.append(f"{path.parent.name} could not be rendered.")
            continue
        try:
            attachment = original_pdf(repo, path, meta)
            if attachment:
                append_pdf(doc, "review", attachment, article_url(path, "pdf"), warnings)
        except (ValueError, OSError):
            warnings.append(f"{path.parent.name} original PDF unavailable.")
        yield doc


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
        if entry.get("pdf"):
            append_pdf(doc, "published", checked(entry["pdf"]), "/" + entry["pdf"], warnings)
        yield doc
