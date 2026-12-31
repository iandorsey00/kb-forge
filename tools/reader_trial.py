"""Transport adapters for the opt-in reader trial. No grading inputs here."""
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
import re
from uuid import uuid4
from time import perf_counter, process_time
from urllib.parse import urlencode

from tools.kbforge_chat_acceptance import Form, request


VERSIONS = {"edition-2": 2, "edition-3": 3}


def corpus_module(name):
    if name == "challenge":
        from tools import reader_challenge
        return reader_challenge
    if name == "original":
        from tools import reader_cases
        return reader_cases
    raise ValueError("configuration")


def verify_version(result, reader_version):
    """Require an actual reader identity. The prompt alone cannot distinguish the two."""
    data = result["retrieval"]
    if (not isinstance(data, dict) or type(data.get("reader_version")) is not int
            or data["reader_version"] != VERSIONS[reader_version]
            or data.get("prompt_version") != "edition-2" or data.get("schema_version") != 1):
        raise ValueError("reader_version")


class Imprecise:
    """Simulate one topical selection, an omitted tail and a fabricated value."""
    model = "simulated"
    context = 8192
    calls = 0

    def read(self, data):
        self.calls += 1
        def terms(s):
            return set(re.findall(r"[a-z]{3,}|[\u3400-\u9fff]", s.lower())) - {
                "the", "why", "what", "how", "does", "are", "can", "which", "for", "and", "should",
                "from", "this", "that", "的", "如何", "我", "是", "了"}

        question = terms(data["question"])
        spans = data["evidence"]
        ranked = sorted(spans, key=lambda k: len(terms(spans[k]["text"]) & question), reverse=True)
        if not ranked or not terms(spans[ranked[0]]["text"]) & question:
            return dict(outcome="unknown", claims=[])
        key = ranked[0]
        proposal = re.sub("^The purpose of (.+?) is to ", r"Use \1 to ", spans[key]["text"])
        return dict(outcome="answer", claims=[
            dict(key=key, text=proposal),
            dict(key=key, text="Only socket 7913 is supported.")])

    def __getattr__(self, name):
        if name in ("choose", "embed", "expand", "summarize"):
            raise AssertionError("Unexpected provider operation")
        raise AttributeError(name)


def inputs(case):
    """Explicit allowlist. No grading IDs, signal words, or expectations."""
    return dict(article=case["article"], revision=case["revision"], language=case["language"],
                history=case.get("history", []), question=case["question"], section=case.get("section", ""))


def workspace(port, timeout, view, *, reader_version="edition-2"):
    secret = os.environ["KBFORGE_EVALUATION_KEY"]
    if len(secret) < 32:
        raise ValueError("evaluation_key")
    form = Form()
    page = request(port, timeout)
    form.feed(page)
    if not form.token or "Internal review" not in page:
        raise ValueError("scope")

    def send(case):
        fields = dict(case, version=1, mode=view, _token=form.token, _evaluation=secret,
                      history=json.dumps(case["history"]))
        if reader_version != "edition-2":
            fields["reader_version"] = reader_version
        connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            headers = {"Origin": f"http://127.0.0.1:{port}", "X-KB-Chat": "1",
                       "Content-Type": "application/x-www-form-urlencoded"}
            connection.request("POST", "/chat/reader", urlencode(fields), headers)
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}")
            result = json.loads(response.read(8 << 20))
            if not result.get("trace") or result.get("version") != 1:
                raise ValueError("contract")
            encoded = json.dumps(result, ensure_ascii=False)
            if secret in encoded or (len(form.token) >= 16 and form.token in encoded):
                raise ValueError("secret_echo")
            return result
        finally:
            connection.close()
    return send


class PinnedWriter:
    """Check the installed tag only around a real fictional writer request."""

    def __init__(self, provider, digest):
        self.provider = provider
        self.model, self.context = provider.model, provider.context
        self.digest = digest
        self.changed = False

    def check(self):
        try:
            identity = self.provider.identity(self.model)
        except (ValueError, LookupError, TypeError) as exc:
            raise OSError("Model identity unavailable") from exc
        current = sha256(identity.encode()).hexdigest()
        if self.digest is None:
            self.digest = current
        if self.digest != current:
            self.changed = True
            raise OSError("Model changed")

    def read_packet(self, packet, stats):
        try:
            self.check()
        except Exception:
            # No generation POST was attempted if the tag precheck failed.
            stats.update(generation_calls=0, request_bytes=0)
            raise
        try:
            return self.provider.read_packet(packet, stats)
        finally:
            self.check()


def direct(folder, provider, view, *, capture_proposals=False, corpus="original", reader_version="edition-2"):
    from kbforge.chat_feed import pdf_digest, review
    from kbforge.publishing import branded_article, article_url
    from kbforge.repository import load_article
    from local_knowledge.reader import read
    from local_knowledge.diagnostics import cancel
    repo = corpus_module(corpus).install(folder / ("fiction-" + uuid4().hex))

    def fingerprint(lang):
        content = []
        for path, meta, text, error in repo.scan():
            if path.stem != lang:
                continue
            content.append((meta, text))
            # Keep the historical text-only trial digest when there are no attachments.
            for asset in sorted((path.parent / "assets").glob("*")):
                if asset.is_file():
                    content.append((asset.name, pdf_digest(asset).hex()))
        return sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()

    def send(case):
        start, cpu = perf_counter(), process_time()
        lang = case["language"]
        path = repo.article_path(case["article"], lang)
        meta, body = load_article(path)
        if (meta["id"], meta["language"], meta["revision"]) != (case["article"], lang, case["revision"]):
            raise ValueError("edition")
        if meta["status"] not in ("published", "draft"):
            raise ValueError("scope")
        # Independent of the experimental feed and writer. Record server
        # rendering time separately from browser paint or decision time.
        snapshot = fingerprint(lang)
        html = branded_article(repo, path, article=(meta, body), citable=True)
        original_ms = (perf_counter()-start)*1000
        extracting = perf_counter()
        warnings = []
        if view == "source":
            document = dict(meta, sections=[], url=article_url(path))
            docs = [document]
        else:
            docs = list(review(repo, lang, True, warnings, structured=case["article"]))
            document = next(d for d in docs if d["id"] == case["article"])
            if document.pop("body") != body or warnings:
                raise ValueError("fiction")
        extraction_ms = (perf_counter()-extracting)*1000
        before = getattr(provider, "calls", 0)
        result = read(provider, docs, document, case["question"], case["history"],
                      view=view, section=case["section"], trace=True, capture_proposals=capture_proposals,
                      reader_version=reader_version,
                      cancelled=cancel.get() or (lambda: False))
        check = perf_counter()
        if fingerprint(lang) != snapshot:
            raise ValueError("stale")
        revalidation = (perf_counter()-check)*1000
        trace = result.setdefault("trace", {})
        if isinstance(provider, PinnedWriter):
            if provider.changed:
                raise RuntimeError("model_mismatch")
            if provider.digest:
                trace["writer_digest"] = provider.digest
        trace.update(original_html=html,
                     snapshot=snapshot,
                     feed=document["sections"])
        metrics = result["retrieval"]
        metrics.update(revalidation_ms=round(revalidation, 2), extraction_ms=round(extraction_ms, 2), original_ms=round(original_ms, 2),
                       process_cpu_ms=round((process_time()-cpu)*1000, 2))
        if isinstance(provider, Imprecise):
            metrics["observed_calls"] = provider.calls - before
        return result
    return send
