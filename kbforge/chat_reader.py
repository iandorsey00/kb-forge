"""Review-only edition capability. No locator table, AI caches or client-supplied paths."""
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import hmac
import json
import os
import re
import select
import socket
from time import perf_counter
from typing import NamedTuple

from . import chat, chat_feed
from .presentation import original_pdf
from .publishing import article_url, branded_article
from .repository import Repository


READER_VERSIONS = {"edition-2": 2, "edition-3": 3}


class Authorization(NamedTuple):
    key: str
    drafts: bool
    port: str
    reader_version: str


class Stale(ValueError):
    pass


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


def authorized(handler, private):
    key = os.getenv("KNOWLEDGE_REVIEW_KEY", "")
    evaluation = os.getenv("KBFORGE_EVALUATION_KEY", "")
    version = os.getenv("KNOWLEDGE_READER_VERSION", "edition-2")
    if (not chat.review_enabled(handler) or os.getenv("KBFORGE_CHAT_READER") != "1"
            or version not in READER_VERSIONS
            or len(key) < 32 or key in (os.getenv("KNOWLEDGE_PUBLISHED_KEY"), os.getenv("KNOWLEDGE_INDEX_KEY"))
            or private and (len(evaluation) < 32 or evaluation in
                            (key, os.getenv("KNOWLEDGE_PUBLISHED_KEY"), os.getenv("KNOWLEDGE_INDEX_KEY"))
                            or not hmac.compare_digest(evaluation.encode(), private.encode()))):
        raise PermissionError()
    return Authorization(key, os.getenv("KBFORGE_CHAT_DRAFTS") == "1", os.getenv("KNOWLEDGE_PORT", "8777"), version)


def identity(repo, path, meta, body):
    pdf = original_pdf(repo, path, meta)
    assets = {}
    folder = path.parent / "assets"
    if folder.exists():
        if folder.resolve() != folder.absolute():
            raise Stale()
        for asset in sorted(folder.iterdir()):
            if asset == pdf or asset.name in body:
                if asset.resolve() != asset.absolute() or not asset.is_file():
                    raise Stale()
                assets[asset.name] = chat_feed.pdf_digest(asset).hex()
    return digest([meta, body, assets]), assets.get(pdf.name) if pdf else None


def signed(handler, auth, article, fingerprint):
    key, drafts, port, version = auth
    repo = handler.repo
    payload = [1, version, str(repo.root), repo.config, repo.templates, handler.token, drafts, port, article, fingerprint]
    return hmac.digest(key.encode(), encode(payload), "sha256").hex()


def eligible(path, meta, language, drafts):
    return (path.stem == language == meta.get("language") and meta.get("id") == path.parent.name
            and meta.get("status") in (("draft", "published") if drafts else ("published",)))


def issue(handler, path, meta, body):
    auth = authorized(handler, "")
    if not eligible(path, meta, path.stem, auth.drafts):
        return ""
    return signed(handler, auth, meta["id"], identity(handler.repo, path, meta, body)[0])


def inventory(handler, auth, fields):
    """Bind the complete language/scope, independently of text extraction."""
    repo = Repository(handler.repo.root)
    language = fields["language"]
    if (language not in repo.config["languages"] or repo.config != handler.repo.config
            or repo.templates != handler.repo.templates):
        raise Stale()
    entries, selected, records = {}, None, []
    for path, meta, body, error in repo.scan():
        if disconnected(handler.connection):
            raise ConnectionAbortedError()
        if error or not eligible(path, meta, language, auth.drafts):
            continue
        ident = meta["id"]
        fingerprint, pdf = identity(repo, path, meta, body)
        entries[ident] = fingerprint, pdf
        records.append((path, meta, body, error))
        if fields.get("_evaluation"):
            match = ident == fields["article"] and str(meta["revision"]) == fields["revision"]
        else:
            match = hmac.compare_digest(fields["locator"], signed(handler, auth, ident, fingerprint))
        if match:
            selected = path, meta, body
    if not selected:
        raise Stale()
    return digest([str(repo.root), repo.config, repo.templates, language, auth.drafts, entries]), selected, entries, records


def disconnected(peer):
    return select.select([peer], [], [], 0)[0] and not peer.recv(1, socket.MSG_PEEK)


def call(auth, payload, peer):
    raw = encode(payload)
    if len(raw) > 32 << 20:
        raise ValueError()
    client = HTTPConnection("127.0.0.1", int(auth.port), timeout=int(os.getenv("KBFORGE_CHAT_TIMEOUT", "300")))
    try:
        client.request("POST", "/v1/reader", raw, {"Authorization": "Bearer " + auth.key, "Content-Type": chat.JSON})
        ready = select.select([peer, client.sock], [], [], client.timeout)[0]
        if not ready:
            raise TimeoutError()
        if peer in ready and disconnected(peer):
            raise ConnectionAbortedError()
        reply = client.getresponse()
        if reply.status == 403:
            raise PermissionError()
        if reply.status == 409:
            raise Stale()
        if reply.status != 200:
            raise ValueError()
        result = json.loads(reply.read(4 << 20))
        if (result["version"] != 1 or result.pop("snapshot") != payload["snapshot"]
                or not isinstance(result["retrieval"], dict)
                or type(result["retrieval"].get("reader_version")) is not int
                or result["retrieval"]["reader_version"] != READER_VERSIONS[auth.reader_version]
                or result["edition"]["id"] != payload["article"]):
            raise Stale()
        return result
    finally:
        client.close()


def request(handler, fields):
    start = perf_counter()
    private = fields.get("_evaluation", "")
    auth = authorized(handler, private)
    allowed = {"_token", "language", "version", "mode", "question", "history", "section"}
    allowed.update(("_evaluation", "article", "revision", "reader_version") if private else ("locator",))
    if (fields.keys() - allowed or fields["version"] != "1" or fields["mode"] not in ("source", "assist")
            or private and fields.get("reader_version", "edition-2") != auth.reader_version
            or not private and not re.fullmatch("[0-9a-f]{64}", fields.get("locator", ""))):
        raise Stale()
    snapshot, selected, entries, records = inventory(handler, auth, fields)
    path, meta, body = selected
    language, article = fields["language"], meta["id"]
    source = fields["mode"] == "source"
    warnings = []
    if source:
        # The native view doesn't depend on successful extraction or on any reader filters.
        pin = {k: meta[k] for k in ("id", "title", "language", "status", "revision")}
        pin.update(products=meta.get("products", []), url=article_url(path), sections=[])
        docs = [pin]
    else:
        docs = []
        for doc in chat_feed.review(handler.repo, language, auth.drafts, warnings, structured=article, records=records):
            if disconnected(handler.connection):
                raise ConnectionAbortedError()
            docs.append(doc)
        pin = next((d for d in docs if d["id"] == article), None)
        if (not pin or pin.pop("body") != body or any(
                d.get("attachment_digest") != entries[d["id"]][1] for d in docs)
                or any(meta[k] != pin[k] for k in ("status", "revision", "title"))
                or {d["id"] for d in docs} != entries.keys()):
            raise Stale()
    extraction = perf_counter() - start
    html = None
    render = perf_counter()
    if private:
        # The surrounding related-article menu is outside the evaluated edition.
        html = branded_article(handler.repo, path, article=(dict(meta, related=[]), body), citable=True)
    original_ms = round((perf_counter() - render) * 1000, 2)
    data = dict(version=1, reader_version=auth.reader_version, documents=docs, language=language, article=article, snapshot=snapshot,
                view=fields["mode"], drafts=auth.drafts, trace=bool(private), section=fields.get("section", ""),
                history=json.loads(fields["history"]), question=fields["question"])
    if authorized(handler, private) != auth:
        raise Stale()
    result = call(auth, data, handler.connection)
    check = perf_counter()
    if private:
        result["retrieval"]["original_ms"] = original_ms
        result["trace"].update(original_html=html, snapshot=snapshot, requested=article,
                               revision=meta["revision"], scope="review", drafts=auth.drafts)
    else:
        result.pop("trace", None)
    if (inventory(handler, auth, fields)[0] != snapshot or authorized(handler, private) != auth
            or result["edition"]["revision"] != meta["revision"]):
        raise Stale()
    result["retrieval"].update(extraction_ms=round(extraction * 1000, 2),
                               revalidation_ms=round((perf_counter() - check) * 1000, 2),
                               total_ms=round((perf_counter() - start) * 1000, 2))
    return encode(result)


def workspace(handler, fields):
    if not chat.SLOTS.acquire(blocking=False):
        return handler.send_content("{}", 503, chat.JSON)
    try:
        result = request(handler, fields)
    except ConnectionAbortedError:
        return
    except PermissionError:
        return handler.send_content("{}", 403, chat.JSON)
    except Stale:
        return handler.send_content("{}", 409, chat.JSON)
    except (ValueError, OSError, HTTPException, LookupError, TypeError, RecursionError):
        return handler.send_content("{}", 503, chat.JSON)
    finally:
        chat.SLOTS.release()
    handler.send_content(result, content_type=chat.JSON)
