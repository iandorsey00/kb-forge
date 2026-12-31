"""Article candidates and task selection. Hints are never passed to the writer."""
from collections import defaultdict
from dataclasses import replace
import re
from time import perf_counter

from .diagnostics import Cancelled, checkpoint, elapsed, reject
from .query import understand
from .retrieval import lexical, retrieve
from .summaries import clean
from .topics import terms
from .procedures import allowed_operation

CODE = re.compile(r"(?<![a-z0-9])([a-z]{1,12})[-_ ]?(\d{1,6})(?:[-_]?([a-z]{1,4}))?(?![a-z0-9])", re.I)
LABELS = set("step page chapter figure table port input output hdmi usb display screen windows version model vlan tcp udp uses produces has is at after for by within requires only to in and than about".split())
FOLLOW = re.compile(r"^(?:and |what (?:about|if)|where |can i |do i |which |how about|it |that |那|如果|还有|可以|需要)", re.I)


def codes(text):
    return {a.lower()+b+c.lower() for a,b,c in CODE.findall(text) if a.lower() not in LABELS}


def query(provider, rows, question, history, language, expand, data):
    focus = question
    # If the earlier turn explicitly compared two codes, the other one
    # can be resolved only when a subsequent user turn named one of them.
    if history and re.search(r"other model|另一.*型号", question, re.I):
        prior_codes = set().union(*(codes(turn) for turn in history))
        remaining = prior_codes - codes(history[-1])
        if len(prior_codes) == 2 and len(remaining) == 1:
            focus += " " + re.sub(CODE, "", history[0]) + " " + next(iter(remaining))
    elif history and FOLLOW.search(question) and not codes(question):
        previous = history[-1]
        prior = understand(rows, previous, (), language)
        now = understand(rows, question, (), language)
        if not now.task or now.task == prior.task:
            focus += " " + previous
        elif codes(previous):
            focus += " " + " ".join(sorted(codes(previous)))
    plan = understand(rows, focus, (), language)
    variants = list(plan.variants)
    if question not in variants:
        variants.append(question)
    strategy = "deterministic"
    start = perf_counter()
    if expand and rows and callable(getattr(provider, "expand", None)):
        # Explicit model and a unique matching operation need no additional
        # generation. Do not depend on the language model for eligibility.
        explicit = codes(focus)
        if explicit:
            from .units import anchored
            direct = {r["id"] for r in rows if anchored(r["heading"], plan.task, plan.focus)
                      and codes(r["title"] + " " + " ".join(r["products"])) & explicit}
            if len(direct) == 1:
                data.update(expansion_ms=elapsed(start), expansion="direct")
                return replace(plan, original=question, variants=tuple(dict.fromkeys(variants)))
        checkpoint()
        data["expansion_calls"] = 1
        try:
            hint = provider.expand(question, language)
            if (not isinstance(hint, str) or not 0 < len(hint.strip()) <= 160 or
                    clean(hint) != hint or codes(hint) - codes(focus) or
                    not allowed_operation(focus, hint) or re.search(r"[.!?。！？\n]|\b(?:must|requires?|because|cannot|supports?)\b|必须|因为", hint, re.I)):
                raise ValueError()
            # Append search terms only. Original identifiers and polarity survive.
            variants.insert(1, plan.focus + " " + hint)
            data["expansion_completed"] = True
            strategy = "assisted"
        except Cancelled:
            raise
        except Exception:
            reject("invalid_expansion")
            strategy = "fallback"
        checkpoint()
    data.update(expansion_ms=elapsed(start), expansion=strategy)
    return replace(plan, original=question, variants=tuple(dict.fromkeys(variants)))


def applicability(rows, question, data):
    """Score identity independently of eligibility. Check body before a mismatch."""
    target = codes(question)
    by_id = defaultdict(list)
    for i, row in enumerate(rows):
        by_id[row["id"]].append(i)
    scores = {}
    for key, positions in by_id.items():
        r = rows[positions[0]]
        labels = codes(" ".join([r["title"], *r["products"]]))
        if not target:
            scores[key] = 0
        elif target & labels:
            scores[key] = 2
        elif any(target & codes(rows[i]["heading"] + " " + rows[i]["excerpt"]) for i in positions):
            scores[key] = 1
        elif labels:
            reject("model_mismatch")
        else:
            scores[key] = -1
    data.update(product_boosts=sum(v > 0 for v in scores.values()),
                product_penalties=sum(v < 0 for v in scores.values()),
                product_exclusions=len(by_id)-len(scores), eligible_articles=len(by_id))
    return [i for i,r in enumerate(rows) if r["id"] in scores], scores


def menu(rows, plan, history, vectors, boosts, hints, data):
    if not rows:
        data.update(article_ranks=[], candidate_articles=0)
        return [], {}
    ranked, _ = retrieve(rows, plan, history, vectors, False, None)
    # Protect individual winners even when a fused list favors repeated vocabulary.
    streams = list(lexical(rows, [terms(q) for q in plan.variants])) + list(vectors)
    ranks = []
    winners = []
    best = {}
    points = defaultdict(float)
    for i, score in ranked:
        key = rows[i]["id"]
        if key not in best:
            best[key] = i
            points[key] = 1/(4+len(best))
    for stream in streams:
        order = {}
        if stream and max(stream) != min(stream):
            for i in sorted(range(len(rows)), key=stream.__getitem__, reverse=True):
                if stream[i] <= 0:
                    break
                key = rows[i]["id"]
                if key not in order:
                    order[key] = len(order)+1
                    if len(order) == 1:
                        winners.append(key)
                    points[key] += .1/(5+len(order))
                    best.setdefault(key, i)
        ranks.append(order)
    focus = terms(plan.focus)
    for key in best:
        points[key] += .025*boosts[key]
        points[key] += .003*min(4, len(terms(hints.get(key, "")) & focus))
    pool = sorted(best, key=lambda k: (-points[k], rows[best[k]]["status"] != "published", k))[:30]
    keys = list(dict.fromkeys(pool[:5]+winners+pool))[:15]
    index = {key: rows[best[key]]["_ordinal"] for key in keys}
    data.update(article_ranks=list(index.values()), candidate_articles=len(keys),
                stream_ranks=[[order.get(k, 0) for k in keys] for order in ranks],
                summary_candidates=sum(k in hints for k in keys))
    catalog = {}
    for n, key in enumerate(keys, 1):
        row = rows[best[key]]
        catalog[str(n)] = dict(title=clean(row["title"])[:90], products=[clean(p)[:48] for p in row["products"][:3]],
            status=row["status"], heading=clean(row["heading"])[:110], excerpt=clean(row["excerpt"])[:200],
            summary=hints.get(key, "")[:240])
    return keys, catalog


def choose(provider, plan, history, catalog, keys, language, data):
    if not keys:
        return []
    checkpoint()
    start = perf_counter()
    selected = ["1"]
    outcome = "ranked"
    if len(keys) > 1 and callable(getattr(provider, "choose", None)):
        data["selection_calls"] = 1
        try:
            value = provider.choose(plan.original, history, catalog, language)
            outcome, selected = value["outcome"], value["keys"]
            if (outcome not in ("primary", "alternatives", "clarify", "unknown")
                    or not isinstance(selected, list) or len(selected) > 2
                    or any(not isinstance(k,str) or k not in catalog for k in selected)
                    or len(set(selected)) != len(selected)
                    or len(selected) != dict(primary=1, alternatives=2, clarify=0, unknown=0)[outcome]):
                raise ValueError()
            data["selection_completed"] = True
        except Cancelled:
            raise
        except Exception:
            reject("invalid_selection")
            outcome, selected = "invalid", []
        checkpoint()
    data.update(selection_ms=elapsed(start), selection_outcome=outcome)
    data["original_selection_count"] = len(selected)
    if len(selected) == 2:
        a,b = (catalog[k] for k in selected)
        # Only accept a second method for explicit alternatives or a separate
        # requested property with a documentary witness absent in the primary.
        def words(c):
            return terms(c["heading"] + " " + c["excerpt"])
        gap = (terms(plan.focus) & words(b)) - words(a)
        multiple = re.search(r"\b(?:or|options?|alternatives?|methods?|ways|compare)\b|或者|方式|方法|对比", plan.focus, re.I)
        if not (multiple or gap and re.search(r"\band\b|和|及", plan.focus, re.I)):
            selected = selected[:1]
            reject("unjustified_secondary")
    return [keys[int(k)-1] for k in selected]
