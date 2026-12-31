"""Fuse article ranks before selecting evidence. A long article gets one vote per list."""
from collections import Counter, defaultdict
import math
import re

from .evidence import rank, REFERENCE
from .units import anchored
from .procedures import CONSOLE, allowed_operation
from .safety import DIRECTIVE
from .topics import terms

POOL = 30


def lexical(rows, queries, *, tokenize=None):
    """BM25 with a separate heading signal. Count matching tokens only."""
    union = set.union(*map(set, queries))
    features, frequencies = [], Counter()
    extract = terms if tokenize is None else lambda text: set(tokenize(text))
    for r in rows:
        title = extract(r["title"]) & union
        heading = extract(r["heading"]) & union
        body = r["excerpt"]
        hits = extract(body) & union
        words = (list(tokenize(body)) if tokenize else
                 re.findall(r"[a-z]+|[0-9]+|[\u3400-\u9fff]", body.casefold()))
        tf = Counter(w for w in words if w in hits)
        for w in hits:
            tf.setdefault(w, 1)
        tf.update(heading)
        frequencies.update(hits | heading | title)
        features.append((len(words), tf, heading, title))
    avg = sum(n for n, *_ in features) / max(1, len(features)) or 1
    idf = {w: math.log((len(rows)+1)/(n+.5)) for w,n in frequencies.items()}
    for query in queries:
        scores = []
        for n, tf, heading, title in features:
            norm = 1.2 * (.25 + .75*n/avg)
            scores.append(sum(idf[w] * (2.2*t/(t+norm) + (w in heading)) for w,t in tf.items() if w in query)
                          + .2*sum(idf[w] for w in title & query))
        yield scores


def retrieve(rows, plan, history, vectors, search, data):
    if not plan.task or not rows:
        ranked = rank(rows, plan.focus, history, vectors[0], search)
        articles = list(dict.fromkeys(rows[i]["id"] for i,_ in ranked))[:POOL]
    else:
        questions = [terms(plan.focus), terms(plan.expansion)]
        scores = list(lexical(rows, questions))
        # Tied/absent semantic values contain no information. Never let
        # document iteration order determine an RRF contribution.
        streams = [(scores[0], .12), (scores[1], .08)]
        streams.extend((v, w) for v, w in zip(vectors, (.48, .32, .08)) if max(v) != min(v))
        article_scores = defaultdict(float)
        passage_scores = defaultdict(float)
        eligible = []
        for i,r in enumerate(rows):
            title, heading, text = r["title"], r["heading"], r["excerpt"]
            if (REFERENCE.match(text) or DIRECTIVE.search(heading) or ("\n" not in text and DIRECTIVE.search(text)) or
                    (CONSOLE.search(title) and not CONSOLE.search(plan.focus)) or
                    not allowed_operation(plan.focus, heading)):
                continue
            if scores[0][i] or scores[1][i] or any(stream[i] > .45 for stream in vectors):
                eligible.append(i)
        for stream, weight in streams:
            seen = set()
            last = None
            for i in sorted(eligible, key=stream.__getitem__, reverse=True):
                value = stream[i]
                if value <= 0:
                    break
                if value != last:
                    position = len(seen) + 1
                    last = value
                key = rows[i]["id"]
                contribution = weight / (60 + position)
                if key not in seen:
                    article_scores[key] += contribution
                    seen.add(key)
                passage_scores[i] += contribution
        # Prefer matching tasks over incidental mentions of common objects.
        for i in eligible:
            r = rows[i]
            key = r["id"]
            if key not in article_scores:
                continue
            if (anchored(r["heading"], plan.task, plan.focus)
                    or plan.task == "power" and anchored(r["excerpt"], plan.task, plan.focus)):
                passage_scores[i] += .025
            if not allowed_operation(plan.focus, r["excerpt"]) and "\n" not in r["excerpt"]:
                passage_scores[i] *= .15
        best = {}
        for i,s in passage_scores.items():
            key = rows[i]["id"]
            best[key] = max(best.get(key,0), s)
        articles = sorted(best, key=lambda k: -(best[k] + article_scores[k]*.35))[:POOL]
        ranked = sorted(((i, s + article_scores[rows[i]["id"]]*.35) for i,s in passage_scores.items()),
                        key=lambda pair: (-pair[1], rows[pair[0]]["status"] != "published"))
    if data is not None:
        # Only request-local ordinal positions leave the engine, never document IDs.
        indexes = {r["id"]: r["_ordinal"] for r in rows}
        data["article_ranks"] = [indexes[key] for key in articles]
        data["candidate_articles"] = len(articles)
    return ranked, set(articles)
