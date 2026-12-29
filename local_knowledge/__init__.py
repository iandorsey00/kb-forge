"""Local hybrid retrieval. Only the supplied snapshot is searchable."""
import math
import os
from threading import Lock

from .cache import VectorCache, fingerprint
from .evidence import grounded, rank, render, select, stops_for, unique, unknown


def chunks(documents, scope, language):
    for doc in documents:
        if doc["status"] != "published" and not (scope == "review" and doc["status"] == "draft"):
            continue
        if doc["language"] != language:
            continue
        for section in doc["sections"]:
            text = section["text"].strip()
            for start in range(0, len(text), 800):
                yield dict(id=doc["id"], title=doc["title"], language=language,
                           revision=doc["revision"], status=doc["status"],
                           heading=section["heading"], url=section["url"],
                           excerpt=text[start:start + 960])
                if start + 960 >= len(text):
                    break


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
            q = unit(self.provider.embed([query])[0])
            vectors = {k: v for k, v in vectors.items()
                       if len(v) == len(q) and math.isclose(math.hypot(*v), 1, rel_tol=1e-5)}
            missing = {k: t for k, t in zip(keys, texts) if k not in vectors}
            pending = list(missing)
            for i in range(0, len(pending), 24):
                batch = pending[i:i + 24]
                result = self.provider.embed([missing[k] for k in batch])
                fresh = dict(zip(batch, map(unit, result), strict=True))
                if any(len(v) != len(q) for v in fresh.values()):
                    raise ValueError("Incompatible vector dimensions")
                if identity() != model:
                    raise ValueError("Embedding model changed during indexing")
                self.cache.save(partition, fresh)
                vectors.update(fresh)
        if identity() != model:
            raise ValueError("Embedding model changed during search")
        return [sum(a*b for a, b in zip(q, vectors[key], strict=True)) for key in keys]

    def ask(self, scope, documents, language, question, history=(), search=False):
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
        ranked = rank(rows, question, history, similarities, search)
        retrieval = dict(candidates=len(ranked), scores=[round(s, 3) for _, s in ranked[:8]])
        diagnostics = retrieval if os.getenv("KNOWLEDGE_DIAGNOSTICS") == "1" else None
        if search:
            sources = unique(rows[i] for i, _ in ranked)[:5]
            answer = "" if sources else unknown(language)
        else:
            stopping = stops_for(rows, question, history)
            if stopping:
                answer, sources = render(stopping, language)
            elif not (candidates := select(rows, ranked, question)):
                answer, sources = unknown(language), []
            else:
                try:
                    answer, sources = grounded(self.provider, candidates, question, history, language, diagnostics)
                except (ValueError, TypeError, RecursionError):
                    answer, sources = "", candidates[:5]
                    warnings.append("No verifiable answer. Check the matching passages.")
                except Exception:
                    answer, sources = "", candidates[:5]
                    warnings.append("Generation unavailable. Showing matching passages.")
        return dict(answer=answer, sources=sources, warnings=warnings,
                    retrieval=retrieval)
