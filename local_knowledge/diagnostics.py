"""Opt-in, request-local counters. Never retain prompts, paths or excerpts."""
from contextvars import ContextVar
from time import perf_counter

current = ContextVar("knowledge_metrics", default=None)


def metrics():
    return dict(path="abstain", safety_reason=None, abstention=None, rejected={},
                generation_attempted=False, generation_completed=False, generation_model=None,
                embedding_requests=0, cache_hits=0, cache_misses=0, generation_ms=0,
                retrieval_ms=0, extraction_ms=0, pdf_warnings={})


def reject(reason, count=1):
    if (data := current.get()) is not None and count:
        data["rejected"][reason] = data["rejected"].get(reason, 0) + count


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)
