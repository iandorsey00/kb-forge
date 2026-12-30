"""Optional same-origin gateway. Browser input never selects credentials or sources."""
from collections import Counter
from html import escape
from http.client import HTTPConnection, HTTPException
from ipaddress import ip_address
import json
import os
from pathlib import Path
from threading import BoundedSemaphore
from time import perf_counter

SLOTS = BoundedSemaphore(2)
SCRIPT = Path(__file__).with_name("chat.js")
JSON = "application/json; charset=utf-8"


def review_enabled(handler):
    root = os.getenv("KBFORGE_CHAT_COLLECTION")
    return bool(root and handler.repo and os.getenv("KNOWLEDGE_REVIEW_KEY")
                and ip_address(handler.server.server_address[0]).is_loopback
                and Path(root).is_absolute() and Path(root).resolve() == handler.repo.root)


def page(languages, label, token=""):
    options = "".join(f"<option>{escape(lang)}</option>" for lang in languages)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Chat · KB Forge</title><style>
*{{box-sizing:border-box}}body{{margin:auto;max-width:50rem;padding:1rem;color:#172f40;
background:#f3f6f8;font:1rem/1.55 system-ui}}nav,form,header{{display:flex;align-items:center;
gap:.8rem;flex-wrap:wrap}}nav,header{{justify-content:space-between}}a{{color:#075d70}}
section,form{{padding:1rem;background:white;border:1px solid #d6e1e5;border-radius:.8rem;margin:1rem 0}}
p,summary,details{{overflow-wrap:anywhere;white-space:pre-wrap}}summary{{cursor:pointer}}
button,select,textarea{{font:inherit;padding:.55rem;border-radius:.45rem;border:1px solid #899ca6}}
button{{cursor:pointer;color:white;background:#075d70}}button:disabled{{opacity:.55}}
textarea{{width:100%;resize:vertical}}strong{{color:#8b4200}}h1{{margin:.4rem 0}}
</style><script defer src="/chat.js"></script>
<nav><a href="/">← KB Forge</a><button id="clear">New chat</button></nav>
<header><h1>Ask the documentation</h1><label>Language <select>{options}</select></label></header>
<strong>{label}</strong><p>Check numbered sources before acting. This conversation stays in this tab.</p>
<main aria-live="polite"></main><div role="status"></div>
<form method="post" autocomplete="off"><input type="hidden" name="_token" value="{escape(token)}">
<textarea required maxlength="1000" name="question" aria-label="Question" rows="3"
placeholder="Ask a question or follow up…" autofocus></textarea>
<button value="chat">Ask</button><button value="search">Find passages</button></form></html>"""


def query(scope, source, values):
    if not SLOTS.acquire(blocking=False):
        raise ValueError("Chat busy")
    try:
        return request_answer(scope, source, values)
    finally:
        SLOTS.release()


def request_answer(scope, source, values):
    from .chat_feed import published, review
    from .repository import LANGUAGE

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
        return list(review(source, language, os.getenv("KBFORGE_CHAT_DRAFTS") == "1", notices))

    credential = f"KNOWLEDGE_{scope.upper()}_KEY"
    key = os.environ[credential]
    request_start = perf_counter()
    data = dict(documents=snapshot(warnings), language=language, question=values["question"],
                history=history, extractive=values.get("style") == "extractive")
    extraction = perf_counter() - request_start
    route = "/v1/search" if values["mode"] == "search" else "/v1/chat"
    client = HTTPConnection("127.0.0.1", int(os.getenv("KNOWLEDGE_PORT", "8777")),
                            timeout=int(os.getenv("KBFORGE_CHAT_TIMEOUT", "300")))
    try:
        client.request("POST", route, json.dumps(data, ensure_ascii=False).encode(),
                       {"Authorization": "Bearer " + key, "Content-Type": JSON})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("Query failed")
        result = json.loads(response.read(1 << 20))
        # Publication changes, retirement and deletion invalidate in-flight answers.
        start = perf_counter()
        if os.getenv(credential) != key or snapshot([]) != data["documents"]:
            raise ValueError("Source changed")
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
    if method == "GET" and path == "/chat.js":
        return handler.send_content(SCRIPT.read_bytes(), content_type="text/javascript")
    if method == "GET":
        label = "Internal review · " + ("Includes unapproved drafts" if
                os.getenv("KBFORGE_CHAT_DRAFTS") == "1" else "Published editions only")
        return handler.send_content(page(handler.repo.config["languages"], label, handler.token))
    try:
        result = query("review", handler.repo, values)
        if not review_enabled(handler):
            return handler.send_content("{}", 403, JSON)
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
            fields = parse_qs(handler.rfile.read(size).decode(), max_num_fields=8)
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
