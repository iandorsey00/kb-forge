"""Local hybrid retrieval. Only the supplied snapshot is searchable."""
from collections import Counter
import math
import re
from threading import Lock

from .cache import VectorCache, fingerprint


STOP_WORDS = set("a an and are can do does for how i in is it of on or the to what with".split())


def terms(text):
    return set(re.findall(r"[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+", text.casefold())) - STOP_WORDS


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
            missing = {k: t for k, t in zip(keys, texts) if k not in vectors}
            pending = list(missing)
            for i in range(0, len(pending), 24):
                batch = pending[i:i + 24]
                result = self.provider.embed([missing[k] for k in batch])
                fresh = dict(zip(batch, map(unit, result), strict=True))
                if identity() != model:
                    raise ValueError("Embedding model changed during indexing")
                self.cache.save(partition, fresh)
                vectors.update(fresh)
        q = unit(self.provider.embed([query])[0])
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
        words = list(map(terms, texts))
        frequencies = Counter(w for group in words for w in group)
        current, prior = terms(question), terms(" ".join(history))
        weights = {w: math.log((len(rows)+1)/(n+0.5)) + 0.2 for w, n in frequencies.items()}
        lexical = [sum(weights[w] for w in group & current) +
                   0.35 * sum(weights[w] for w in group & prior) for group in words]
        warnings = []
        similarities = [0.] * len(rows)
        try:
            similarities = self.semantic(scope, language, rows, texts, "\n".join([*history, question]))
        except Exception:
            warnings.append("Embeddings unavailable. Using keyword search.")
        scores = [s + 0.55 * x/(x+2) for s, x in zip(similarities, lexical)]
        sources = []
        for i in sorted(range(len(rows)), key=scores.__getitem__, reverse=True):
            if lexical[i] or similarities[i] >= 0.45:
                sources.append(rows[i])
                if len(sources) == 5:
                    break
        answer = ""
        if not sources:
            answer = "No matching evidence in this language."
        elif not search:
            try:
                evidence = {str(n): {k: v for k, v in row.items() if k != "url"}
                            for n, row in enumerate(sources, 1)}
                answer = self.provider.generate(dict(previous_questions=history, question=question,
                                                     language=language, evidence=evidence))
                refs = re.findall(r"\[(\d+)\]", answer)
                if not refs or any(ref not in evidence for ref in refs):
                    answer = ""
                    warnings.append("No verifiable answer. Check the sources below.")
            except Exception:
                answer = ""
                warnings.append("Generation unavailable. Showing matching passages.")
        return dict(answer=answer, sources=sources, warnings=warnings)
