"""Local hybrid retrieval. Only the supplied snapshot is searchable."""
import math
from hashlib import sha256
import os
import re
from sqlite3 import Error as SQLiteError
from threading import Lock
from contextlib import nullcontext
from time import perf_counter

from . import article, catalog, preflight
from .cache import VectorCache, fingerprint
from .diagnostics import Cancelled, cancel, checkpoint, count, current, elapsed, metrics, reject
from .evidence import grounded, render, select, unique, unknown
from .safety import ESCALATE, RECOVERY, STOP, WARNING
from .topics import query_terms, scoped
from .query import understand
from .retrieval import retrieve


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


def blocks(heading, text):
    """Short inline subheadings in imported text delimit procedures.
    Keep conditional leads and warnings attached to their instructions.
    """
    group = []
    label = heading
    for line in text.splitlines():
        name = line.strip()
        if (name.endswith((":", "：")) and len(name) < 90 and len(name) > 2
                and not WARNING.search(name) and not re.search(
                    r"\b(?:if|when|unless|only|before|after|except|must|required|until|do not)\b|若|如果|仅|除非|必须",
                    name, re.I)):
            if group:
                yield label, "\n".join(group).strip()
            group = []
            label = " / ".join(filter(None, (heading, name[:-1])))
        else:
            group.append(line)
    if group:
        yield label, "\n".join(group).strip()


def chunks(documents, scope, language, *, original=False):
    for doc in documents:
        if doc["status"] != "published" and not (scope == "review" and doc["status"] == "draft"):
            continue
        if doc["language"] != language:
            continue
        for section in doc["sections"]:
            block = section["heading"], section["text"]
            for heading, text in ([block] if original else blocks(*block)):
                for excerpt in ([text] if original else passages(text)):
                    products = doc.get("products")
                    yield dict(id=doc["id"], title=doc["title"], language=language,
                               revision=doc["revision"], status=doc["status"],
                               heading=heading, url=section["url"], excerpt=excerpt,
                               products=[p for p in products if isinstance(p, str)] if isinstance(products, list) else [])


def unit(vector):
    length = math.hypot(*vector)
    if not length or not math.isfinite(length):
        raise ValueError("Invalid embedding")
    return [v / length for v in vector]


def describe(row):
    return " ".join(row[k] for k in ("id", "title", "heading", "excerpt"))


class EmbeddingUnavailable(ValueError):
    """A model or service failure independent of batch content."""


class Engine:
    def __init__(self, provider, cache_path=None, *, pipeline=None, style=None, expand=None, summaries=None):
        self.pipeline = pipeline or os.getenv("KNOWLEDGE_PIPELINE", "legacy")
        self.style = style or os.getenv("KNOWLEDGE_STYLE", "structured")
        self.expand = os.getenv("KNOWLEDGE_EXPAND") == "1" if expand is None else expand
        self.catalog = summaries
        if self.pipeline not in ("legacy", "article") or self.style not in ("structured", "natural"):
            raise ValueError("Unknown pipeline or style")
        self.provider = provider
        if cache_path and not callable(getattr(provider, "embedding_identity", None)):
            raise ValueError("Persistent caching requires a provider with embedding_identity().")
        self.cache = VectorCache(cache_path)
        self.lock = Lock()
        self._validated = {}

    def embed(self, texts, kind):
        if (data := current.get()) is not None:
            data[kind] += 1
            if not getattr(self.provider, "reports_calls", False):
                data["embedding_requests"] += 1
        return self.provider.embed(texts)

    def _fill(self, partition, identity, model, missing, vectors, dimensions):
        """Salvage independent batches and isolate bad inputs. Never align a
        short response with the first N keys or persist an invalid vector.
        """
        data = current.get()
        pending = list(missing)
        failures = 0

        def batch(keys):
            nonlocal failures
            checkpoint()
            try:
                result = self.embed([missing[k] for k in keys], "passage_calls")
            except EmbeddingUnavailable as exc:
                count("batch_failures", "model_unavailable" if str(exc) == "model_unavailable" else "provider_http")
                raise
            except ValueError:
                count("batch_failures", "input_rejected")
                failures += 1
                if len(keys) == 1:
                    self.cache.refused(partition, keys[0])
                    if data is not None:
                        data["refused_chars"] = max(data.get("refused_chars", 0), len(missing[keys[0]]))
                elif failures < 16:
                    middle = len(keys) // 2
                    batch(keys[:middle])
                    batch(keys[middle:])
                return
            except Exception as exc:
                count("batch_failures", "timeout" if isinstance(exc, TimeoutError) else "provider")
                raise
            if not isinstance(result, (list, tuple)) or len(result) != len(keys):
                count("batch_failures", "length")
                failures += 1
                return
            fresh = {}
            for key, vector in zip(keys, result, strict=True):
                try:
                    if len(vector) != dimensions:
                        count("invalid_vectors", "response_dimension")
                        continue
                    fresh[key] = unit(vector)
                except (TypeError, ValueError, OverflowError):
                    count("invalid_vectors", "response_norm")
            if len(fresh) != len(keys):
                count("batch_failures", "invalid_vector")
                failures += 1
            if not fresh:
                return
            if identity() != model:
                count("batch_failures", "model_changed")
                raise ValueError("Embedding model changed during indexing")
            self.cache.save(partition, fresh)
            vectors.update(fresh)
            if data is not None:
                data["vectors_saved"] += len(fresh)

        for i in range(0, len(pending), 24):
            if failures >= 16:  # Bound retries for a persistently broken provider.
                break
            batch(pending[i:i+24])

    def semantic(self, scope, language, rows, texts, query, warnings, indices, *,
                 authoritative=True, collection="", legacy_cache=None, cached_only=False):
        partition = fingerprint(scope, language) if authoritative else fingerprint("search", collection, language)
        data = current.get()
        with self.lock:
            checkpoint()
            if not rows:
                if authoritative:
                    self.cache.reconcile(partition, set())
                    self.cache.deferred(partition, set())
                    self._validated.clear()
                return [[]]
            identity = getattr(self.provider, "embedding_identity", lambda: "session")
            model = identity()
            if not isinstance(model, str) or not model:
                raise ValueError("Unknown embedding model")
            namespace = getattr(self.provider, "cache_namespace", type(self.provider).__module__)
            keys = [fingerprint(namespace, model, row["status"], text)
                    for row, text in zip(rows, texts, strict=True)]
            active = set(keys)
            cache_start = perf_counter()
            if authoritative:
                vectors = self.cache.reconcile(partition, active, fingerprint(namespace, model))
            else:
                vectors = self.cache.lookup(partition, active)
                if legacy_cache:
                    try:
                        legacy_keys = {}
                        for row, key in zip(rows, keys, strict=True):
                            legacy_keys.setdefault(row["language"], set()).add(key)
                        for lang, candidates in legacy_keys.items():
                            vectors.update(self.cache.lookup(fingerprint("review", lang),
                                                            candidates - vectors.keys(), source=legacy_cache))
                    except (OSError, ValueError, SQLiteError):
                        count("invalid_vectors", "legacy_cache_unavailable")
            if data is not None:
                data["vector_lookup_ms"] = data.get("vector_lookup_ms", 0) + elapsed(cache_start)
            if cached_only and not vectors:
                return [[0.] * len(indices)]
            if data is not None:
                data.update(vectors_loaded=len(vectors), distinct_keys=len(active))
            query_start = perf_counter()
            queries = [unit(v) for v in self.embed(list(query), "query_calls")]
            if data is not None:
                data["query_embedding_ms"] = elapsed(query_start)
            q = queries[0]
            if len(queries) != len(query) or any(len(v) != len(q) for v in queries):
                raise ValueError("Invalid query embeddings")
            # Recheck the exact packed bytes on every SQLite read. Only
            # unchanged vectors of the expected dimension can reuse a norm
            # check. The memo never supplies a vector or an eligible key.
            validated = {}
            reused = 0
            previous = self._validated.get(partition, {})
            for key, vector in list(vectors.items()):
                digest = sha256(vector).digest() if isinstance(vector, memoryview) else None
                if len(vector) != len(q):
                    count("invalid_vectors", "cached_dimension")
                elif digest and previous.get(key) == digest:
                    validated[key] = digest
                    reused += 1
                    continue
                elif not math.isclose(math.hypot(*vector), 1, rel_tol=1e-5):
                    count("invalid_vectors", "cached_norm")
                else:
                    if digest:
                        validated[key] = digest
                    continue
                del vectors[key]
            self._validated = {partition: validated}
            missing = {k: t for k, t in zip(keys, texts) if k not in vectors}
            if data is not None:
                data.update(cache_hits=len(vectors), cache_misses=len(missing),
                            reused_norm_checks=reused, scored_vectors=len(indices))
            deferred = self.cache.deferred(partition, missing, prune=authoritative)
            for key in deferred:
                del missing[key]
            if data is not None:
                data["deferred_vectors"] = len(deferred)
            try:
                if not cached_only:
                    self._fill(partition, identity, model, missing, vectors, len(q))
            finally:
                if data is not None:
                    data["vectors_unresolved"] = len(active) - len(vectors)
        if identity() != model:
            raise ValueError("Embedding model changed during search")
        if len(vectors) < len(active):
            warnings.append("Some passages are available only through keyword search.")
            if data is not None:
                data["fallback"] = "partial" if vectors else "lexical"
        dot = getattr(math, "sumprod", lambda a, b: sum(x*y for x, y in zip(a, b, strict=True)))
        candidates = [vectors.get(keys[i]) for i in indices]
        return [[dot(v, vector) if vector is not None else 0. for vector in candidates] for v in queries]

    def ask(self, scope, documents, language, question, history=(), search=False, *, diagnostics=None, extractive=False, cancelled=None, trace=None):
        if diagnostics is None:
            diagnostics = os.getenv("KNOWLEDGE_DIAGNOSTICS") == "1"
        stop = cancel.set(cancelled)
        token = current.set(metrics() if diagnostics else None)
        try:
            with query_terms(), self.catalog.interactive() if self.catalog else nullcontext():
                return self._ask(scope, documents, language, question, history, search, extractive, trace if scope == "review" else None)
        finally:
            current.reset(token)
            cancel.reset(stop)

    def _ask(self, scope, documents, language, question, history, search, extractive, trace):
        started = perf_counter()
        data = current.get()
        if not isinstance(history, (tuple, list)) or not isinstance(question, str):
            raise ValueError("Invalid conversation")
        if not question.strip() or len(question) > 1000 or len(history) > 4 or any(
                not isinstance(turn, str) or len(turn) > 1000 for turn in history):
            raise ValueError("Invalid conversation")
        if self.pipeline == "article":
            documents = list(documents)
        rows = list(chunks(documents, scope, language))
        article_index = {}
        for i, row in enumerate(rows):
            row["_order"] = i
            row["_ordinal"] = article_index.setdefault(row["id"], len(article_index))
        texts = list(map(describe, rows))
        warnings = []
        first = self.pipeline == "article" and not search
        public_metrics = data is not None
        if first:
            if data is None:
                data = metrics()
            data.update(pipeline="article", selection_calls=0, expansion_calls=0, selection_ms=0)
        if not search:
            checkpoint()
            stopping = preflight.emergency(rows, question, history)
            if stopping is not None or preflight.commitment(question):
                retrieval = dict(candidates=0, scores=[])
                answer, sources = render(stopping, language) if stopping else (unknown(language), [])
                if stopping == []:
                    answer += (" 有潜在危险，核实适用的安全说明后再操作。" if language.startswith("zh") else
                               " Possible hazard. Verify the applicable safety instructions before proceeding.")
                if public_metrics:
                    data.update(path="safety" if stopping else "abstain",
                                safety_reason="applicable_conditional_stop" if stopping else None,
                                abstention=None if stopping else "unresolved_hazard" if stopping == [] else "authority",
                                passages=len(rows), filtered=len(sources), citations=len(sources),
                                generation_calls=0, total_ms=elapsed(started))
                    retrieval.update(data)
                return dict(answer=answer, sources=[{k:v for k,v in r.items()
                            if k != "products" and not k.startswith("_")} for r in sources],
                            warnings=warnings, retrieval=retrieval)
        if first:
            plan = catalog.query(self.provider, rows, question, history, language, self.expand, data)
        else:
            plan = understand(rows, question, history, language)
        if data is not None:
            data.update(query_variants=len(plan.variants), expansion=data.get("expansion", "deterministic" if plan.expansion else "none"),
                        intent=plan.task or "general", preparation_ms=elapsed(started))
        # Synchronize the whole authorized partition, but compute dot
        # products only for models eligible for this particular question.
        if first:
            indices, boosts = catalog.applicability(rows, plan.focus, data)
        else:
            indices = scoped(rows, plan.focus, history, plan.family)
        # A document-level match never licenses a sibling variant's steps.
        indices = [i for i in indices if preflight.heading_scope(rows[i], [rows[i]], plan.focus)]
        semantic_start = perf_counter()
        similarities = [[0.] * len(indices)]
        try:
            queries = plan.variants
            if first:
                queries = tuple("Instruct: Given a technical support question, retrieve relevant documentation "
                                "that answers the question.\nQuery: " + q for q in queries)
            similarities = self.semantic(scope, language, rows, texts, queries, warnings, indices)
        except Cancelled:
            raise
        except Exception as exc:
            if data is not None:
                data.update(fallback="lexical", semantic_failure=type(exc).__name__)
            warnings.append("Embeddings unavailable. Using keyword search.")
        if data is not None:
            data["semantic_ms"] = elapsed(semantic_start)
        checkpoint()
        product_filtered = len(rows) - len(indices)
        reject("product", product_filtered)
        if data is not None:
            data["passages"] = len(rows)
        rows = [rows[i] for i in indices]
        if first:
            try:
                answer, sources = article.answer(self, documents, scope, language, question, history,
                    plan, rows, similarities, boosts, data, extractive, trace)
            except Cancelled:
                raise
            except (TypeError, LookupError, ValueError, OSError, RuntimeError, RecursionError):
                data["abstention"] = ("generation_unavailable" if data.get("response_issue") == "provider_failure"
                                      else "invalid_response")
                answer, sources = unknown(language), []
                warnings.append("No verifiable answer. Check the matching passages.")
            data.update(total_ms=elapsed(started), citations=len(sources),
                        generation_calls=int(data["generation_attempted"]))
            data["retrieval_ms"] = round(max(0, data["total_ms"] - data["generation_ms"]
                                               - data["selection_ms"] - data["expansion_ms"]), 2)
            retrieval = dict(candidates=len(rows), scores=[])
            if public_metrics:
                retrieval.update(data)
            return dict(answer=answer, sources=[{k:v for k,v in row.items() if k != "products" and not k.startswith("_")}
                                                for row in sources], warnings=warnings, retrieval=retrieval)
        topic = plan.focus
        ranked, pool = retrieve(rows, plan, history, similarities, search, data)
        retrieval = dict(candidates=len(ranked), scores=[round(s, 3) for _, s in ranked[:8]])
        path, reason, count = "abstain", None, 0
        if trace is not None:
            trace["candidates"] = list(dict.fromkeys(rows[i]["id"] for i,_ in ranked))[:30]
        if search:
            sources = unique(rows[i] for i, _ in ranked)
            if plan.task:
                # Diversify the first page without losing the only relevant
                # section for an article. Subsequent sections fill spare slots.
                best = {}
                for source in sources:
                    best.setdefault(source["id"], source)
                sources = list(best.values()) + [r for r in sources if best[r["id"]] is not r]
            sources = sources[:5]
            path, count = "search", len(sources)
            answer = "" if sources else unknown(language)
        else:
            if not (candidates := select(rows, ranked, plan, pool)):
                reason = "rejected_evidence" if ranked else "no_topic_match" if rows else "empty_scope"
                answer, sources = unknown(language), []
                if product_filtered and not rows:
                    reason = "unmatched_model"
                    answer += " 请确认型号。" if language.startswith("zh") else " Please confirm the model number."
            else:
                checkpoint()
                try:
                    count = len(candidates)
                    if data is not None:
                        data.update(selected_articles=len({r["id"] for r in candidates}), selected_sections=count)
                    answer, sources = grounded(self.provider, candidates, question, history, language, data, extractive, topic)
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
            data.update(generation_calls=int(data["generation_attempted"]), citations=len(sources),
                        total_ms=elapsed(started), path=path, abstention=reason, filtered=count,
                        retrieval_ms=round(max(0, elapsed(started) - data["generation_ms"]), 2))
            retrieval.update(data)
        return dict(answer=answer, sources=[{k: v for k, v in row.items() if k != "products" and not k.startswith("_")}
                                            for row in sources], warnings=warnings,
                    retrieval=retrieval)
