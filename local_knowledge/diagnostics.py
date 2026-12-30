"""Opt-in, request-local counters. Never retain prompts, paths or excerpts."""
from contextvars import ContextVar
from time import perf_counter

cancel = ContextVar("knowledge_cancel", default=None)


class Cancelled(Exception):
    pass


def checkpoint():
    if (cancelled := cancel.get()) and cancelled():
        raise Cancelled()


current = ContextVar("knowledge_metrics", default=None)


def metrics():
    return dict(path="abstain", safety_reason=None, abstention=None, rejected={},
                generation_attempted=False, generation_completed=False, generation_model=None,
                embedding_requests=0, query_calls=0, passage_calls=0, vectors_loaded=0,
                cache_hits=0, cache_misses=0, vectors_saved=0, vectors_unresolved=0,
                invalid_vectors={}, invalidation={}, batch_failures={}, fallback=None, generation_ms=0,
                retrieval_ms=0, extraction_ms=0, pdf_warnings={})


def reject(reason, count=1):
    if (data := current.get()) is not None and count:
        data["rejected"][reason] = data["rejected"].get(reason, 0) + count


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


def count(field, reason, number=1):
    if (data := current.get()) is not None and number:
        counts = data[field]
        counts[reason] = counts.get(reason, 0) + number


# Scoped to a live authenticated review request. Only fixed stage names.
progress = ContextVar("knowledge_progress", default=None)


def stage(name):
    if report := progress.get():
        report(name)
