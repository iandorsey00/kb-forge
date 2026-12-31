"""Optional same-origin gateway. Browser input never selects credentials or sources."""
from collections import Counter
from html import escape
from http.client import HTTPConnection, HTTPException
from ipaddress import ip_address
import json
import os
import select
import secrets
import socket
from pathlib import Path
from string import Template
from threading import BoundedSemaphore
from time import perf_counter

SLOTS = BoundedSemaphore(2)
SCRIPT = Path(__file__).with_name("chat.js")
JSON = "application/json; charset=utf-8"
READER_FIELDS = {"locator", "pin", "article", "section", "version", "edition", "reader", "view", "revision", "reader_version"}


def review_enabled(handler):
    root = os.getenv("KBFORGE_CHAT_COLLECTION")
    return bool(root and handler.repo and os.getenv("KNOWLEDGE_REVIEW_KEY")
                and ip_address(handler.server.server_address[0]).is_loopback
                and Path(root).is_absolute() and Path(root).resolve() == handler.repo.root)


def article_controls(handler, path, meta, body):
    """Keep the ordinary article available even when a pin cannot be issued."""
    if os.getenv("KBFORGE_CHAT_READER") != "1" or not review_enabled(handler):
        return "", ""
    from .chat_reader import issue
    try:
        locator = issue(handler, path, meta, body)
    except (OSError, ValueError, KeyError, TypeError):
        return "", ""
    if not locator:
        return "", ""
    language = escape(path.stem)
    title = "向本文提问" if language.startswith("zh") else "Ask this article"
    products = " · ".join(str(item) for item in (meta.get("products") or []))
    trigger = f'''<button type="button" id="ask-article" lang="{language}" hidden
        aria-controls="article-reader" aria-expanded="false">{title}</button>'''
    return trigger, f'''<link rel="stylesheet" href="/chat/reader.css">
<aside id="article-reader" class="panel no-print" hidden lang="{language}" aria-label="{title}"
 data-id="{escape(path.parent.name)}" data-revision="{escape(str(meta["revision"]))}"
 data-status="{escape(meta["status"])}" data-products="{escape(products)}">
<form method="post" autocomplete="off" action="/chat/reader" data-locator="{escape(locator)}">
{handler.form_token()}<input type="hidden" name="language" value="{language}">
</form></aside><script src="/chat/reader.js" defer></script>'''


def page(languages, label, token=""):
    options = "".join(f"<option>{escape(lang)}</option>" for lang in languages)
    template = Template(SCRIPT.with_suffix(".html").read_text(encoding="utf-8"))
    return template.substitute(options=options, scope=escape(label), token=escape(token),
                               progress="1" if token and os.getenv("KBFORGE_CHAT_PROGRESS") == "1" else "0")


def query(scope, source, values, peer=None):
    if not SLOTS.acquire(blocking=False):
        raise ValueError("Chat busy")
    try:
        return request_answer(scope, source, values, peer)
    finally:
        SLOTS.release()


def request_answer(scope, source, values, peer=None):
    from .chat_feed import published, review
    from .repository import LANGUAGE

    if READER_FIELDS.intersection(values) or values.get("mode") not in ("chat", "search"):
        raise ValueError("Invalid Chat request")
    language = values["language"]
    history = json.loads(values["history"])
    if (not LANGUAGE.fullmatch(language) or not 0 < len(values["question"].strip()) <= 1000
            or not isinstance(history, list) or len(history) > 4
            or any(not isinstance(q, str) or len(q) > 1000 for q in history)):
        raise ValueError("Invalid conversation")
    warnings = []

    def snapshot(notices):
        if scope == "published":
            return list(published(source, language, notices))
        documents = []
        for doc in review(source, language, os.getenv("KBFORGE_CHAT_DRAFTS") == "1", notices):
            if peer and select.select([peer], [], [], 0)[0] and not peer.recv(1, socket.MSG_PEEK):
                raise ConnectionAbortedError()
            documents.append(doc)
        return documents

    credential = f"KNOWLEDGE_{scope.upper()}_KEY"
    key = os.environ[credential]
    request_start = perf_counter()
    data = dict(documents=snapshot(warnings), language=language, question=values["question"],
                history=history, extractive=values.get("style") == "extractive")
    if scope == "review" and values.get("_evaluation") and os.getenv("KBFORGE_EVALUATION_KEY"):
        secret = os.environ["KBFORGE_EVALUATION_KEY"]
        if len(secret) < 32 or not secrets.compare_digest(secret.encode(), values["_evaluation"].encode()):
            raise ValueError("Invalid evaluation credential")
        data["trace"] = True
    if scope == "review" and os.getenv("KBFORGE_CHAT_PROGRESS") == "1":
        data["ticket"] = values.get("ticket", "")
    extraction = perf_counter() - request_start
    route = "/v1/search" if values["mode"] == "search" else "/v1/chat"
    client = HTTPConnection("127.0.0.1", int(os.getenv("KNOWLEDGE_PORT", "8777")),
                            timeout=int(os.getenv("KBFORGE_CHAT_TIMEOUT", "300")))
    try:
        client.request("POST", route, json.dumps(data, ensure_ascii=False).encode(),
                       {"Authorization": "Bearer " + key, "Content-Type": JSON})
        if peer:
            # Plain loopback workspace only. Close the internal request if
            # the tab disconnected. Never consume bytes of a future request.
            readable = select.select([peer, client.sock], [], [], client.timeout)[0]
            if not readable:
                raise TimeoutError()
            if peer in readable and not peer.recv(1, socket.MSG_PEEK):
                raise ConnectionAbortedError()
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("Query failed")
        result = json.loads(response.read(1 << 20))
        # Publication changes, retirement and deletion invalidate in-flight answers.
        start = perf_counter()
        if os.getenv(credential) != key or snapshot([]) != data["documents"]:
            raise ValueError("Source changed")
        if data.get("trace") and os.getenv("KBFORGE_EVALUATION_KEY") != secret:
            raise ValueError("Evaluation authorization changed")
        if not data.get("trace"):
            result.pop("trace", None)
        stats = result.get("retrieval", {})
        if "path" in stats:
            if scope == "review":
                stats["total_ms"] = round((perf_counter() - request_start) * 1000, 2)
                stats["extraction_ms"] = round(extraction * 1000, 2)
                stats["revalidation_ms"] = round((perf_counter() - start) * 1000, 2)
                categories = {"PDF coverage": "partial", "OCR unavailable": "ocr_unavailable",
                              "PDF extraction failed": "failed", "PDF unavailable": "unavailable"}
                stats["pdf_warnings"] = Counter(category for warning in warnings
                                                for label, category in categories.items() if label in warning)
            else:
                # Keep operator diagnostics out of reader responses.
                result["retrieval"] = {key: stats[key] for key in ("candidates", "scores")}
        result["warnings"].extend(warnings)
        return json.dumps(result).encode()
    finally:
        client.close()


def workspace(handler, method, path, values):
    if not review_enabled(handler):
        return handler.send_content("", 404)
    if READER_FIELDS.intersection(values):
        return handler.send_content("{}", 400, JSON)
    if path in ("/chat/reader.js", "/chat/reader.css"):
        if os.getenv("KBFORGE_CHAT_READER") != "1":
            return handler.send_content("", 404)
        mime = "text/javascript" if path.endswith(".js") else "text/css"
        asset = SCRIPT.with_name("chat_reader" + Path(path).suffix)
        return handler.send_content(asset.read_bytes(), content_type=mime)
    if method == "GET" and path == "/chat.js":
        return handler.send_content(SCRIPT.read_bytes(), content_type="text/javascript")
    if method == "GET":
        label = "Internal review · " + ("Includes unapproved drafts" if
                os.getenv("KBFORGE_CHAT_DRAFTS") == "1" else "Published editions only")
        return handler.send_content(page(handler.repo.config["languages"], label, handler.token))
    try:
        if values.get("mode") == "progress" and os.getenv("KBFORGE_CHAT_PROGRESS") == "1":
            client = HTTPConnection("127.0.0.1", int(os.getenv("KNOWLEDGE_PORT", "8777")), timeout=2)
            try:
                client.request("POST", "/v1/progress", json.dumps(dict(ticket=values["ticket"])),
                               {"Authorization": "Bearer " + os.environ["KNOWLEDGE_REVIEW_KEY"]})
                reply = client.getresponse()
                if reply.status == 200:
                    return handler.send_content(reply.read(128), content_type=JSON)
                return handler.send_content("{}", 404, JSON)
            finally:
                client.close()
        result = query("review", handler.repo, values, handler.connection)
        if not review_enabled(handler):
            return handler.send_content("{}", 403, JSON)
    except ConnectionAbortedError:
        return
    except (ValueError, OSError, HTTPException, LookupError, TypeError, RecursionError):
        return handler.send_content("{}", 503, JSON)
    handler.send_content(result, content_type=JSON)


def reader(handler, path, origin):
    from urllib.parse import parse_qs
    from .chat_feed import catalog

    site = handler.server.site
    try:
        if handler.command == "POST":
            size = int(handler.headers.get("Content-Length", 0))
            if (path != "/chat" or handler.headers.get_all("Origin") != [origin]
                    or handler.headers.get("X-KB-Chat") != "1" or not 0 < size <= 65536):
                return handler.reply(403, b"Invalid chat request.")
            fields = parse_qs(handler.rfile.read(size).decode(), keep_blank_values=True, max_num_fields=8)
            if READER_FIELDS.intersection(fields) or any(len(v) != 1 for v in fields.values()):
                return handler.reply(400, b"Invalid chat request.")
            body = query("published", site, {k: v[0] for k, v in fields.items()})
            mime = JSON
        elif path == "/chat.js":
            body, mime = SCRIPT.read_bytes(), "text/javascript"
        else:
            _, entries = catalog(site)
            languages = sorted({e["language"] for e in entries})
            body = page(languages, "Published documentation").encode()
            mime = "text/html; charset=utf-8"
    except (ValueError, OSError, HTTPException, LookupError, TypeError, RecursionError):
        return handler.reply(503, b"Chat unavailable.")
    handler.respond(200, mime, len(body))
    if handler.command != "HEAD":
        handler.wfile.write(body)
