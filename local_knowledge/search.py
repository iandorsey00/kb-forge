"""Generation-free ranking over authorized edition projections."""
from collections import defaultdict
from dataclasses import dataclass
import re
from time import perf_counter
import unicodedata

from . import chunks, describe
from .applicability import ALIAS, INCIDENTAL, codes, excludes
from .diagnostics import Cancelled, cancel, checkpoint, current, elapsed, metrics
from .retrieval import lexical

WORD = re.compile(r"[a-z0-9]+(?:[-_./:+][a-z0-9]+)*|[\u3400-\u9fff]+", re.I)
HAN = re.compile(r"[\u3400-\u9fff]+")
STOP = set("a an and are can do does for how i in is it of on or should the to use what when where which with why".split())
DASHES = str.maketrans("‐‑‒–—−", "------")


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).translate(DASHES).casefold().split())


def tokens(value):
    for word in WORD.findall(normalize(value)):
        if HAN.fullmatch(word):
            yield from (word[i:i + 2] for i in range(len(word) - 1)) if len(word) > 1 else (word,)
        elif word not in STOP:
            yield word
            if not word.isdigit() and not codes(word):
                yield from (part for part in re.split(r"[-_./:+]", word)
                            if part.isalpha() and part != word and part not in STOP)


def contains(text, phrase):
    return bool(phrase and re.search(r"(?<![a-z0-9_-])" + re.escape(phrase) + r"(?![a-z0-9_-])", text))


@dataclass(frozen=True)
class SearchRequest:
    query: str
    language: str = ""
    status: str = ""
    product: str = ""
    category: str = ""
    mode: str = "hybrid"
    page: int = 1

    def __post_init__(self):
        if (not 0 < len(self.query.strip()) <= 1000 or self.status not in ("", "published", "draft")
                or self.mode not in ("hybrid", "lexical") or not 1 <= self.page <= 10000
                or any(len(v) > 200 for v in (self.language, self.product, self.category))):
            raise ValueError("Invalid search request")

    def accepts(self, edition):
        return ((not self.language or edition["language"] == self.language)
                and (not self.status or edition["status"] == self.status)
                and (not self.product or normalize(self.product) in map(normalize, edition["products"]))
                and (not self.category or normalize(self.category) in map(normalize, edition["categories"])))


def applicability(doc, question, passages):
    question = normalize(INCIDENTAL.sub("", question))
    declared = [p for p in doc["products"] if any(c.isalpha() for c in p)]
    names = {normalize(p) for p in declared if contains(question, normalize(p))}
    model_codes = codes(question)
    match = names or codes(" ".join(declared)) & model_codes
    if any(excludes(p["excerpt"], question, model_codes, names) for p in passages):
        return "exclusion"
    if match:
        return "listed"
    if any(contains(question, normalize(alias)) for p in passages for alias in ALIAS.findall(p["excerpt"])):
        return "alias"
    if model_codes and any(codes(p["excerpt"]) & model_codes for p in passages):
        return "mentioned"
    return "unknown"


def search(request, editions, engine=None, *, collection="", legacy_cache=None, cancelled=None,
           cached_only=False):
    """Filters change candidates only. All cache reads/writes are non-authoritative."""
    stats = metrics()
    stats.update(generation_calls=0, selection_calls=0, expansion_calls=0, summary_calls=0)
    marker, stop = current.set(stats), cancel.set(cancelled)
    try:
        return _search(request, editions, engine, collection, legacy_cache, cached_only, stats)
    finally:
        current.reset(marker)
        cancel.reset(stop)


def _search(request, editions, engine, collection, legacy_cache, cached_only, stats):
    start = perf_counter()
    query = normalize(request.query)
    phrases = [normalize(p) for p in re.findall(r'["“]([^"”]+)["”]', request.query)]
    terms = set(tokens(query))
    # Keep CJK runs stronger than an incidental shared bigram.
    phrases.extend(word for word in WORD.findall(query) if len(word) > 2 and HAN.fullmatch(word))
    rows, documents = [], []
    for doc in editions:
        checkpoint()
        if not request.accepts(doc):
            continue
        index = len(documents)
        documents.append(doc)
        rows.extend((index, part) for part in doc["passages"])
    if not rows:
        return dict(results=[], total=0, mode="lexical", timings=stats)
    bm25, = lexical([dict(p, title=documents[i]["title"]) for i, p in rows], [terms], tokenize=tokens)
    signals, labels = [], {}
    for index, (i, part) in enumerate(rows):
        doc = documents[i]
        item = labels.get(i)
        if item is None:
            item = labels[i] = applicability(doc, query, doc["passages"])
        identification = contains(query, normalize(doc["id"]))
        title = contains(query, normalize(doc["title"]))
        heading = normalize(part["heading"])
        body = normalize(part["excerpt"])
        matches = terms & set(tokens(body))
        heading_hits = terms & set(tokens(heading))
        # Only the metadata row scores title/identifier text as its own passage.
        metadata = part["kind"] == "title"
        if metadata:
            evidence = bm25[index] if matches else 0
        else:
            evidence = bm25[index] if matches or heading_hits else 0
        phrase = any(contains(body, p) for p in phrases) or contains(body, query)
        signal = ("identifier" if identification and metadata else "title" if title and metadata else
                  "phrase" if phrase else "passage" if matches else "heading" if heading_hits else
                  "product" if metadata and item in ("listed", "alias", "exclusion") else "")
        score = evidence + 1.1 * len(matches) + .6 * len(heading_hits) + 4 * phrase
        if signal == "product":
            score += 4
        if signal == "identifier":
            score += 15
        elif signal == "title":
            score += 8
        signals.append((score if signal else 0, signal, matches))
    stats["lexical_ms"] = elapsed(start)

    semantic = defaultdict(dict)
    mode = "lexical"
    if engine is not None and request.mode == "hybrid":
        start = perf_counter()
        try:
            # One query embedding across languages. Legacy vector reads use
            # the original partition of each eligible passage.
            candidates = [(i, part) for i, doc in enumerate(documents)
                          for part in chunks([doc], "review", doc["language"])]
            vector_rows = [part for _, part in candidates]
            if vector_rows:
                warnings = []
                similarities, = engine.semantic("review", "", vector_rows, list(map(describe, vector_rows)),
                    (request.query,), warnings, range(len(vector_rows)), authoritative=False,
                    collection=collection, legacy_cache=legacy_cache, cached_only=cached_only)
                for (i, chunk), score in zip(candidates, similarities, strict=True):
                    if score >= .48:
                        anchor = chunk["url"]
                        semantic[i][anchor] = max(score, semantic[i].get(anchor, 0))
                mode = "hybrid-partial" if warnings or not stats["query_calls"] else "hybrid"
        except Cancelled:
            raise
        except Exception:
            mode = "fallback"
        stats["semantic_ms"] = elapsed(start)

    start = perf_counter()
    best = defaultdict(list)
    for (i, part), (score, signal, matches) in zip(rows, signals, strict=True):
        similarity = semantic.get(i, {}).get(part.get("section_url"), 0)
        if score or similarity and part["kind"] in ("heading", "pdf"):
            best[i].append((score, similarity, signal or "related", matches, part))
    lexical_order = sorted(best, key=lambda i: -max(row[0] for row in best[i]))
    semantic_order = sorted(best, key=lambda i: -max(semantic.get(i, {}).values(), default=0))
    ranks = defaultdict(float)
    for order, weight, feature in (
        (lexical_order, 1, lambda i: max(row[0] for row in best[i])),
        (semantic_order, .95, lambda i: max(semantic.get(i, {}).values(), default=0)),
    ):
        previous = None
        for ordinal, i in enumerate(order, 1):
            value = feature(i)
            if not value:
                break
            if value != previous:
                rank = ordinal
                previous = value
            ranks[i] += weight / (15 + rank)
    for i in best:
        doc = documents[i]
        ranks[i] += (.18 * contains(query, normalize(doc["id"])) +
                     .055 * contains(query, normalize(doc["title"])) +
                     {"listed": .035, "alias": .025, "exclusion": .014}.get(labels[i], 0))
    ordered = sorted(best, key=lambda i: (-ranks[i], documents[i]["id"], documents[i]["language"]))
    page = 10
    results = []
    for i in ordered[(request.page - 1) * page:request.page * page]:
        doc = documents[i]
        hits = sorted(best[i], key=lambda r: (-r[0], -r[1], r[4]["position"]))
        parts = []
        positions = set()
        for _, _, signal, matches, part in hits:
            if part["position"] in positions:
                continue
            positions.add(part["position"])
            literals = matching_literals(part["excerpt"], matches)
            parts.append(dict(part, signal=signal, matches=literals))
            if len(parts) == 8:
                break
        results.append(dict(edition=doc, applicability=labels[i], passages=parts))
    stats.update(ranking_ms=elapsed(start), passages=len(rows), editions=len(documents))
    return dict(results=results, total=len(ordered), mode=mode, timings=stats)


def matching_literals(text, matches):
    literals = []
    for match in WORD.finditer(text):
        original = match[0]
        found = set(tokens(original)) & matches
        if not found:
            continue
        if HAN.fullmatch(original):
            literals.extend(original[i:i+2] for i in range(len(original))
                            if normalize(original[i:i+2]) in found)
        else:
            literals.append(original)
    return list(dict.fromkeys(literals))[:30]
