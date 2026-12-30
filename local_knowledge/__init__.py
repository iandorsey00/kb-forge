"""Local hybrid retrieval. Only the supplied snapshot is searchable."""
import math
import os
import re
from threading import Lock
from time import perf_counter

from .cache import VectorCache, fingerprint
from .diagnostics import current, elapsed, metrics, reject
from .evidence import grounded, rank, render, select, unique, unknown
from .safety import ESCALATE, RECOVERY, STOP, WARNING, stops_for
from .topics import query_terms, scoped


def passages(text):
    """Pack sentences without cutting a warning or detaching its escalation."""
    if len(text) <= 960:
        if text:
            yield text
        return
    group = []
    length = 0
    for part in re.split(r"(?<=[.!?])\s+|(?<=[。！？])|\n\s*\n", text):
        if not part:
            continue
        # Keep numbered lists, conditional leads, and escalation or recovery
        # instructions together even when they cross the packing target.
        continuation = (ESCALATE.match(part) or RECOVERY.search(part) or
                        re.match(r"^\d+[.)]", part) or group and
                        (re.fullmatch(r"\d+[.)]", group[-1]) or
                         re.search(r"(?:\bif\b|\bwhen\b|如果|若)[^.!?。！？]*[,:，：]$", group[-1], re.I)))
        if group and not continuation and (length + len(part) >= 960 or
                                            STOP.search(part) or WARNING.search(part)):
            yield "\n".join(group)
            group = []
            length = 0
        group.append(part)
        length += len(part) + 1
    if group:
        yield "\n".join(group)


def chunks(documents, scope, language):
    for doc in documents:
        if doc["status"] != "published" and not (scope == "review" and doc["status"] == "draft"):
            continue
        if doc["language"] != language:
            continue
        for section in doc["sections"]:
            text = section["text"].strip()
            for excerpt in passages(text):
                yield dict(id=doc["id"], title=doc["title"], language=language,
                           revision=doc["revision"], status=doc["status"],
                           heading=section["heading"], url=section["url"],
                           excerpt=excerpt, products=doc.get("products") or [])


def unit(vector):
    length = math.hypot(*vector)
    if not length or not math.isfinite(length):
        raise ValueError("Invalid embedding")
    return [v / length for v in vector]


def describe(row):
    return " ".join(row[k] for k in ("id", "title", "heading", "excerpt"))


class Engine:
    def __init__(self, provider, cache_path=None):
        self.provider = provider
        if cache_path and not callable(getattr(provider, "embedding_identity", None)):
            raise ValueError("Persistent caching requires a provider with embedding_identity().")
        self.cache = VectorCache(cache_path)
        self.lock = Lock()

    def embed(self, texts):
        if (data := current.get()) is not None and not getattr(self.provider, "reports_calls", False):
            data["embedding_requests"] += 1
        return self.provider.embed(texts)

    def semantic(self, scope, language, rows, texts, query):
        partition = fingerprint(scope, language)
        with self.lock:
            if not rows:
                self.cache.reconcile(partition, set())
                return []
            identity = getattr(self.provider, "embedding_identity", lambda: "session")
            model = identity()
            if not isinstance(model, str) or not model:
                raise ValueError("Unknown embedding model")
            keys = [fingerprint(type(self.provider).__module__, model, row["status"], text)
                    for row, text in zip(rows, texts, strict=True)]
            vectors = self.cache.reconcile(partition, set(keys))
            q = unit(self.embed([query])[0])
            vectors = {k: v for k, v in vectors.items()
                       if len(v) == len(q) and math.isclose(math.hypot(*v), 1, rel_tol=1e-5)}
            missing = {k: t for k, t in zip(keys, texts) if k not in vectors}
            if (data := current.get()) is not None:
                data.update(cache_hits=len(vectors), cache_misses=len(missing))
            pending = list(missing)
            for i in range(0, len(pending), 24):
                batch = pending[i:i + 24]
                result = self.embed([missing[k] for k in batch])
                fresh = dict(zip(batch, map(unit, result), strict=True))
                if any(len(v) != len(q) for v in fresh.values()):
                    raise ValueError("Incompatible vector dimensions")
                if identity() != model:
                    raise ValueError("Embedding model changed during indexing")
                self.cache.save(partition, fresh)
                vectors.update(fresh)
        if identity() != model:
            raise ValueError("Embedding model changed during search")
        if hasattr(math, "sumprod"):  # Native dot product on Python 3.12+
            return [math.sumprod(q, vectors[key]) for key in keys]
        return [sum(a*b for a, b in zip(q, vectors[key], strict=True)) for key in keys]

    def ask(self, scope, documents, language, question, history=(), search=False, *, diagnostics=None):
        if diagnostics is None:
            diagnostics = os.getenv("KNOWLEDGE_DIAGNOSTICS") == "1"
        token = current.set(metrics() if diagnostics else None)
        try:
            with query_terms():
                return self._ask(scope, documents, language, question, history, search)
        finally:
            current.reset(token)

    def _ask(self, scope, documents, language, question, history, search):
        started = perf_counter()
        data = current.get()
        if not isinstance(history, (tuple, list)) or not isinstance(question, str):
            raise ValueError("Invalid conversation")
        if not question.strip() or len(question) > 1000 or len(history) > 4 or any(
                not isinstance(turn, str) or len(turn) > 1000 for turn in history):
            raise ValueError("Invalid conversation")
        rows = list(chunks(documents, scope, language))
        texts = list(map(describe, rows))
        warnings = []
        similarities = [0.] * len(rows)
        try:
            similarities = self.semantic(scope, language, rows, texts, "\n".join([*history, question]))
        except Exception:
            warnings.append("Embeddings unavailable. Using keyword search.")
        if data is not None:
            data["semantic_ms"] = elapsed(started)
        indices = scoped(rows, question, history)
        reject("product", len(rows) - len(indices))
        if data is not None:
            data["passages"] = len(rows)
        rows = [rows[i] for i in indices]
        similarities = [similarities[i] for i in indices]
        ranked = rank(rows, question, history, similarities, search)
        retrieval = dict(candidates=len(ranked), scores=[round(s, 3) for _, s in ranked[:8]])
        path, reason, count = "abstain", None, 0
        if search:
            sources = unique(rows[i] for i, _ in ranked)[:5]
            path, count = "search", len(sources)
            answer = "" if sources else unknown(language)
        else:
            stopping = stops_for(rows, question, history)
            if stopping:
                path, count = "safety", len(stopping)
                if data is not None:
                    data["safety_reason"] = "applicable_conditional_stop"
                answer, sources = render(stopping, language)
            elif not (candidates := select(rows, ranked, question)):
                reason = "no_relevant_evidence"
                answer, sources = unknown(language), []
            else:
                try:
                    count = len(candidates)
                    answer, sources = grounded(self.provider, candidates, question, history, language, data)
                    if data and data.get("conflict") == "documentary":
                        path = "conflict"
                    elif sources:
                        path = "selection"
                    else:
                        reason = "insufficient_evidence"
                except (ValueError, TypeError, RecursionError):
                    answer, sources = "", candidates[:5]
                    reason = "invalid_response"
                    warnings.append("No verifiable answer. Check the matching passages.")
                except Exception:
                    answer, sources = "", candidates[:5]
                    reason = "generation_unavailable"
                    warnings.append("Generation unavailable. Showing matching passages.")
        if data is not None:
            data.update(path=path, abstention=reason, filtered=count,
                        retrieval_ms=round(max(0, elapsed(started) - data["generation_ms"]), 2))
            retrieval.update(data)
        return dict(answer=answer, sources=[{k: v for k, v in row.items() if k != "products"}
                                            for row in sources], warnings=warnings,
                    retrieval=retrieval)
