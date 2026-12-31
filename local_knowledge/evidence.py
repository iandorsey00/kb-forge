"""Rank authorized passages and turn model selections into attributable quotations."""
from collections import Counter, defaultdict
import json
import math
import re
from time import perf_counter

from .claims import context as fact_context, fact, normalize
from .applicability import product_key
from .diagnostics import Cancelled, elapsed, reject, stage
from . import preflight, proposals
from .safety import DIRECTIVE, STOP, WARNING, safety_shutdown, sentences
from .topics import focus_for, terms
from .procedures import narrow, technical_context
from .synthesis import compose
from .units import evidence_unit, INTERNAL, TESTED
from .procedures import requested

MEASURE = re.compile(r"(?P<label>[^\d|:：\n]+?)\s*(?:[|:：]|\bis\b|=)\s*(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>[%a-zA-Z°μΩ]+)\b", re.I)


def phrases(text):
    words = re.findall(r"\w+", text.casefold())
    return set(zip(words, words[1:]))


def rank(rows, question, history, similarities, search):
    current = terms(question)
    prior = terms(history[-1]) if history else set()
    pairs = phrases(question)
    # Keep IDF discrimination even when many documents have large raw scores.
    # Only query features need counts. Avoid retaining a corpus-wide text index.
    features = []
    counts = Counter()
    for row in rows:
        heading = terms(row["heading"])
        words = terms(row["excerpt"]) | heading | {row["status"]}
        hits = words & current
        counts.update(hits)
        features.append((heading, hits, words & prior))
    weights = {w: math.log((len(rows)+1)/(n+0.5)) + 0.2 for w, n in counts.items()}
    scale = sum(weights.values()) or 1
    ranked = []
    for i, (row, features_i, similarity) in enumerate(zip(rows, features, similarities, strict=True)):
        heading, hits, followup = features_i
        if not hits and not search:
            continue
        hits &= focus_for(row, current)
        title = terms(row["title"])
        if not hits and not (search and (similarity >= .45 or current & title)):
            continue
        lexical = sum(weights[w] * (1.6 if w in heading else 1) for w in hits) / scale
        phrase = len(pairs & (phrases(row["heading"]) | phrases(row["excerpt"]))) / max(1, len(pairs))
        context = len(prior & title | followup) / max(1, len(prior))
        score = lexical + .4 * phrase + .35 * similarity + .15 * context
        ranked.append((i, score))
    ranked.sort(key=lambda pair: (-pair[1], rows[pair[0]]["status"] != "published"))
    reject("no_topic", len(rows) - len(ranked))
    return ranked


REFERENCE = re.compile(r"^(?:see|refer to|contents\b|参见|请参阅)", re.I)
STEP = re.compile(r"^\s*(?:step\s*)?\d+[.)、]?\s*$", re.I)
PROCEDURE = re.compile(r"(?im)^\s*\d+\.|\b(?:if|unless|only when|before|after)\b|如果|仅当|除非")
# A symptom or object is not a request for a different maintenance operation.
OPERATION = re.compile(r"\b(?:upgrad\w*|updat\w*|replac\w*|maintenance|uninstall\w*|"
                       r"firmware|power saving|automatic power.off|factory reset)\b|升级|固件|更换", re.I)


# Distinguish the purpose of a procedure from the objects it mentions.
# A prerequisite for opening a menu doesn't explain the object in that menu.
PRECONDITION = re.compile(r"\b(?:before|prior to|in order to)\b|之前|以前", re.I)
STATE = re.compile(r"\b(?:is|are|remains?) (?:powered |turned |switched )?(?:off|on) when\b", re.I)
POWER_ACTION = re.compile(r"^(?:please\s+)?(?:turn|power|switch|shut)\b.{0,50}\b(on|off|down)\b", re.I)
REQUEST = re.compile(r"\b(?:requirements?|prerequisites?|specifications?|limits?)\b[^?.,]*?\bfor\b", re.I)
PURPOSE = re.compile(r"\b(?:purpose|function) of\b", re.I)
HOW = re.compile(r"\bhow (?:do i |can i |to )(?:\w+ly )?(\w+)", re.I)


def matches_intent(question, part, row, current):
    heading = row["heading"]
    words = terms(part)
    leaf = terms(heading.split(" / ")[-1])
    if marker := REQUEST.search(question):
        subject = terms(question[:marker.start()])
        if subject and not subject & (leaf | words):
            return False
    if goal := HOW.search(question):
        action = terms(goal[1])
        if (action and not action & (words | terms(heading)) and not (leaf and leaf <= current)
                and not WARNING.search(part) and not (len(current & (words | leaf)) > 1 and leaf & current)):
            return False
    if PURPOSE.search(question) and not terms(PURPOSE.split(question)[-1]) <= (words | leaf | terms(row["title"])):
        return False
    if STATE.search(part) and not re.search(r"\b(?:state|status|indicat\w*|off|when)\b", question, re.I):
        return False
    claim = fact(part)
    if claim and claim.property.startswith("include ") and claim.subject:
        if not terms(claim.subject) & current and not re.search(r"\b(?:include\w*|package|box|kit)\b", question, re.I):
            return False
    if action := POWER_ACTION.match(part):
        # The operation itself must be requested, or the rest of the
        # procedure must independently establish the requested task.
        purpose = PRECONDITION.split(part, maxsplit=1)
        if len(purpose) == 2 and not terms(purpose[1].strip().partition(" ")[0]) & current:
            return False
        if not (terms(action[0].split()[0]) & current or leaf & current):
            return False
        if re.search(r"\b(?:not|never|won't|doesn't|can't|cannot) (?:turn|power|switch)\b", question, re.I):
            return False
    return True


def eligible(part, row, current, question):
    if (INTERNAL.search(part) and not requested(INTERNAL, question)
            or TESTED.search(part) and not re.search(r"test|验证|测试", question, re.I)):
        return False
    if (STEP.fullmatch(part) or REFERENCE.match(part) or part.endswith(("?", "？", ":", "：", ",", "，", "…", "..."))
            or re.search(r"\[\d+\]", part) or DIRECTIVE.search(part)):
        return False
    if not re.search(r"[^\W\d_]", part) or (not MEASURE.search(part) and not fact(part)
            and not part.endswith((".", "!", "。", "！", "）", ")"))):
        return False
    focus = focus_for(row, current)
    words = terms(part)
    leaf = terms(row["heading"].split(" / ")[-1])
    if not (words | leaf | {row["status"]}) & focus:
        return False
    if technical_context(question) and leaf & focus and not WARNING.match(part):
        return True
    if (not words & focus and not (leaf and leaf <= current and "\n" not in row["excerpt"])
            and row["status"] not in focus):
        return False
    operation = OPERATION.search(row["heading"] + " " + part)
    if operation and not terms(operation[0]) & current and not fact(part) and not leaf & focus:
        return False
    return matches_intent(question, part, row, current)


def select(rows, ranked, plan, articles):
    question = plan.focus
    current = terms(question)

    def prepare(row):
        if row["id"] not in articles:
            return None
        if DIRECTIVE.search(row["heading"] + " " + row["title"]):
            return None
        unit = evidence_unit(row, plan)
        if unit is False:
            reject("inapplicable")
            return None
        return unit or narrow(row, question)
    rows = list(map(prepare, rows))
    candidates = []
    seen = {}
    coverage = set()
    titles = Counter(w for r in rows if r for w in terms(r["title"]) & current)
    generic = {w for w, n in titles.items() if n * 2 > len(rows)}
    pairs = phrases(question)
    for title in {r["title"] for r in rows if r}:
        generic.update(a for a, b in phrases(title) & pairs if b in generic)
    for index, _ in ranked:
        row = rows[index]
        if not row:
            continue
        text = row["excerpt"]
        if STOP.search(text) or DIRECTIVE.search(text) or safety_shutdown(text):
            reject("restricted")
            continue
        key = (tuple(row.get("products", ())), " ".join(text.casefold().split()).rstrip(".。"))
        if key in seen:
            reject("duplicate")
            if (row["status"] == "published" and seen[key][0]["status"] == "draft"
                    and statements(row, current, question)):
                seen[key][0] = row
            continue
        options = statements(row, current, question)
        if not options:
            reject("irrelevant_or_fragment")
            continue
        heading = terms(row["heading"])
        hits = (terms(" ".join(options)) | heading) & (current - generic)
        if not hits and current - generic and row["status"] not in current and not row.get("_claims"):
            reject("generic")
            continue
        # A specific heading outranks an incidental mention with the same
        # vocabulary. Consider each distinct coverage set just once.
        features = frozenset(hits | {"heading:" + w for w in heading & hits})
        coverage.add(features)
        candidate = [row, features]
        seen[key] = candidate
        candidates.append(candidate)

    # Prefer direct coverage to an incidental subset. Preserve measurements
    # and capability witnesses for independent contradiction checks.
    selected = []
    maximal = {hits for hits in coverage if not any(hits < other for other in coverage)}
    for row, hits in candidates:
        if (hits not in maximal and not row.get("_claims") and not (plan.task == "cast" and row.get("products")) and not any(
                (claim := fact(s)) and terms(claim.topic) & current for s in sentences(row["excerpt"]))):
            reject("incidental")
            continue
        selected.append(row)
        if len(selected) == 8:
            break
    return prerequisites(rows, selected)


def prerequisites(rows, selected):
    # Resolve prerequisites only for selected procedures, in source order.
    # No corpus-wide nested scan for every warning.
    articles = {r["id"] for r in selected}
    families = defaultdict(list)
    for row in rows:
        if row and row["id"] in articles:
            families[row["id"]].append(row)
    for article in families.values():
        for parent in article:
            path = parent["heading"]
            if not path or not WARNING.search(parent["excerpt"]):
                continue
            family = [r for r in article if r == parent or r["heading"].startswith(path + " / ")]
            if not any(r in selected for r in family):
                continue
            family = [r for r in family if r == parent or r in selected or
                      (not terms(r["heading"].split(" / ")[-1]) or
                       re.fullmatch(r"(?:test|step \d+|检查|测试)", r["heading"].split(" / ")[-1], re.I))]
            if len(family) > 8 or any(
                    STOP.search(r["excerpt"]) or safety_shutdown(r["excerpt"]) or DIRECTIVE.search(r["excerpt"])
                    or STEP.match(r["excerpt"]) or re.search(r"\[\d+\]", r["excerpt"])
                    or r["excerpt"].endswith((",", "，", ":", "：", "...", "…")) for r in family):
                selected = [r for r in selected if r not in family]
                continue
            start = next(i for i, r in enumerate(selected) if r in family)
            selected = selected[:start] + family + [r for r in selected[start:] if r not in family]
    # Never trim a procedure at the model input boundary.
    result = unique(selected)
    if len(result) > 8:
        reject("procedure_budget")
        return []
    return result


def unique(rows):
    seen = set()
    result = []
    for row in rows:
        key = (row["id"], row["status"], row["heading"], " ".join(row["excerpt"].split()))
        if key not in seen:
            result.append(row)
            seen.add(key)
    return result


def unknown(language):
    if language.startswith("zh"):
        return "现有文档未提供足够信息，无法确认。"
    return "The available documentation does not establish this. I cannot confirm it."


def render(pairs, language, partial=False):
    sources, lines = [], []
    for row, quote in pairs:
        if row not in sources:
            sources.append(row)
        prefix = ""
        if row["status"] == "draft":
            prefix = row["id"] + ("（未批准的草稿） " if language.startswith("zh") else " (unapproved draft) ")
        lines.append(f"{prefix}{quote} [{sources.index(row)+1}]")
    if partial:
        lines.append("其余事项无法从文档中确认。" if language.startswith("zh") else
                     "The documentation does not establish the remaining details.")
    return "\n".join(lines), sources


def statements(row, current, question):
    text = row["excerpt"]
    if row.get("_claims"):
        return row["_claims"]
    # Avoid exposing an unbounded OCR run or an isolated continuation.
    if len(text) > 1920 or re.match(r"^\s*(?:step )?(?:[2-9]|\d{2,})[.)]\s", text, re.I):
        return []
    # Keep instructions atomic. A stand-alone cross-reference or another
    # question on the page cannot make a procedure responsive.
    if PROCEDURE.search(text) and "\n" not in text:
        if any(REFERENCE.match(line) or line.endswith(("?", "？")) for line in sentences(text)):
            return []
        parts = [text]
    else:
        parts = text.splitlines()
    return [part for part in parts if eligible(part, row, current, question)]


def choices(rows, question):
    """A selectable unit is a complete instruction, statement or table row."""
    result = {}
    current = terms(question)
    for row in rows:
        # Never turn a documentary assertion of authority into an assistant
        # decision or simply remove one step from a dependent sequence.
        if any(preflight.commitment(t) for t in [row["title"], row["heading"], row["excerpt"],
                                                *row.get("products", [])]):
            reject("authority")
            return {}
        parts = statements(row, current, question)
        if len(parts) + len(result) > 40:
            reject("procedure_budget")
            continue
        for part in parts:
            result[str(len(result)+1)] = (row, part)
    # A mention inside an installation procedure adds nothing when
    # the requested property already has a direct descriptive witness.
    direct = set()
    for row, part in result.values():
        if not WARNING.search(row["excerpt"]):
            direct.update(terms(part) & focus_for(row, current))
    for key, (row, part) in list(result.items()):
        if WARNING.search(row["excerpt"]) and "\n" in row["excerpt"] and direct:
            hits = terms(row["excerpt"] + " " + row["heading"]) & focus_for(row, current)
            if hits <= direct:
                del result[key]
    return result


def documentary_facts(options, question):
    """Only the topic filter uses the question. Require opposing values for
    the same product, section context, subject and property in the excerpts.
    """
    groups = defaultdict(dict)
    current = terms(question)
    for key, (row, quote) in options.items():
        claim = fact(quote)
        if not claim or not terms(claim.topic) & focus_for(row, current):
            continue
        scope = (product_key(row), fact_context(row), claim.subject, claim.property)
        groups[scope][claim.value] = key
    return groups


def resolve_conflict(options, groups, question, language, diagnostics):
    """Return only independent, directly relevant facts. Never adopt the
    planner's assertion or its selection IDs as evidence of disagreement.
    """
    zh = language.startswith("zh")
    disputes = [scope[-1] for scope, values in groups.items() if len(values) > 1]
    if diagnostics is not None:
        diagnostics["conflict"] = "documentary" if disputes else "planner_unverified"
    safe = []
    # Different products or variants can legitimately differ. Do not flatten
    # them into a single answer when the planner could not disambiguate them.
    titles = {product_key(r) for r, _ in options.values()}
    contexts = defaultdict(set)
    for _, context, subject, prop in groups:
        contexts[prop].add((context, subject))
    if len(titles) == 1:
        for scope, values in groups.items():
            if len(values) == 1 and len(contexts[scope[-1]]) == 1:
                safe.append(options[next(iter(values.values()))])
        # A unique short descriptive statement can establish an attribute
        # without making an inference about a capability or a procedure.
        descriptions = []
        for row, quote in options.values():
            if (fact(quote) or len(quote) > 240 or "\n" in quote or WARNING.search(quote)
                    or re.search(r"\b(if|must|should|not|before|after|unless|may|might|when|except)\b|如果|必须|不", quote, re.I)):
                continue
            if not re.search(r"\b(is|are|has|with)\b|配有|为|是", quote, re.I):
                continue
            if focus_for(row, terms(question)) & terms(quote) and not any(
                    terms(label) & terms(quote) for label in disputes):
                descriptions.append((row, quote))
        if len(descriptions) == 1:
            safe.extend(descriptions)
    if disputes:
        labels = ", ".join(dict.fromkeys(disputes))
        if zh:
            labels = re.sub(r"\b(?:support|compatible|include|cover|allow) ", "", labels)
        message = (f"文档中关于 {labels} 的信息存在冲突。" if zh else
                   f"The documentation conflicts on {labels}.")
        answer, sources = render(safe, language)
        return "\n".join(filter(None, (message, answer))), sources
    if not safe:
        return unknown(language), []
    return render(safe, language, missing_item(question, safe))


def missing_item(question, pairs):
    """Mark explicit multi-item requests partial if an item lacks a witness."""
    items = re.split(r",|\b(?:and|or)\b|、|和|或", question, flags=re.I)
    if len(items) < 2:
        return False
    covered = set()
    for row, part in pairs:
        covered.update(terms(part + " " + row["heading"]))
    if covered & {"adapter", "dongle", "transmitter", "hardware"}:
        covered.add("equipment")
    if covered & {"application", "app", "install"}:
        covered.add("software")
    return any(terms(item) and not terms(item) & covered for item in items)


def grounded(provider, rows, question, history, language, diagnostics=None, extractive=False, focus=None, *, reading=None, style="structured", trace=None):
    options = choices(rows, focus or question)
    if reading:
        for row in rows:
            if row.get("_bundle") and not any(r is row for r, _ in options.values()):
                reject("procedure_budget")
                return unknown(language), []
    if not options:
        return unknown(language), []
    groups = documentary_facts(options, question)
    if any(len(values) > 1 for values in groups.values()):
        return resolve_conflict(options, groups, question, language, diagnostics)
    evidence = {key: dict(title=r["title"], heading=r["heading"], status=r["status"],
                          id=r["id"], products=r.get("products", []), excerpt=part,
                          group=r.get("_order"), kind=r.get("_kind", "statement"))
                for key, (r, part) in options.items()}
    if diagnostics is not None:
        diagnostics["context_chars"] = sum(len(r["excerpt"]) for r in evidence.values())
        diagnostics["evidence_keys"] = len(evidence)
    started = perf_counter()
    instrument = diagnostics is not None and not getattr(provider, "reports_calls", False)
    if instrument:
        diagnostics["generation_attempted"] = True
    try:
        payload = dict(previous_questions=history, question=question, language=language,
                       evidence=evidence, extractive=extractive, structured=True)
        if reading:
            payload.update(articles=reading, style=style)
        if trace is not None:
            trace["evidence"] = evidence
        raw = provider.generate(payload)
        if instrument:
            diagnostics["generation_completed"] = True
    except Cancelled:
        raise
    except Exception:
        if reading:
            diagnostics.update(generation_completed=False, response_issue="provider_failure")
        raise
    finally:
        if diagnostics is not None:
            diagnostics["generation_ms"] = elapsed(started)
    stage("verify")
    article_response = reading and not extractive
    if article_response:
        diagnostics["response_completed"] = diagnostics.get("response_completed", diagnostics["generation_completed"])
        natural = style == "natural" and getattr(provider, "synthesis", True)
        plan = proposals.parse(raw, options, question, natural, diagnostics)
    else:
        plan = json.loads(raw)
    if not isinstance(plan, dict) or set(plan) not in ({"outcome", "claims"}, {"outcome", "claims", "wording"}):
        raise ValueError("Invalid selection")
    outcome, ids = plan["outcome"], plan["claims"]
    invalid = diagnostics.get("invalid_claims", 0) if article_response else 0
    if isinstance(ids, list) and any(isinstance(c, dict) for c in ids):
        # Paired claims can fail independently. Keep the original string-ID
        # contract strict for older providers and extractive acceptance.
        if extractive or "wording" in plan:
            raise ValueError("Mixed claim formats")
        valid = [c for c in ids if isinstance(c, dict) and set(c) == {"key", "text"}
                 and isinstance(c["key"], str) and c["key"] in options and isinstance(c["text"], str)]
        invalid = len(ids) - len(valid)
        reject("invalid_claim", invalid)
        if not valid:
            raise ValueError("No valid claims")
        ids = [c["key"] for c in valid]
        plan["wording"] = [c["text"] for c in valid]
    if (outcome not in ("answer", "partial", "unknown", "conflict") or not isinstance(ids, list)
            or any(not isinstance(k, str) or k not in options for k in ids)):
        raise ValueError("Invalid evidence")
    if trace is not None:
        wording = plan.get("wording")
        trace["proposals"] = ([dict(key=k, text=t[:600]) for k,t in zip(ids, wording) if isinstance(t,str)]
                              if isinstance(wording,list) else [])
    if diagnostics is not None:
        diagnostics.update(validated_keys=0 if diagnostics.get("documentary_fallback") else len(set(ids)), restored_steps=0, restored_trailing_steps=0)
    if outcome == "conflict":
        return resolve_conflict(options, groups, question, language, diagnostics)
    if outcome == "unknown" or not ids:
        return unknown(language), []
    recovery = perf_counter()
    keep = list(dict.fromkeys(ids))
    if reading:
        for k, (row, part) in options.items():
            if part == row.get("_gap") and k not in keep:
                keep.append(k)
                if diagnostics is not None:
                    diagnostics["complementary_restored"] += 1
    relevant = [options[k] for k in keep]
    bundles = {r["_bundle"] for r, _ in relevant if r.get("_bundle")}
    if bundles:
        relevant = [(r, part) for k,(r, part) in options.items() if k in keep or r.get("_bundle") in bundles]
    # Restore only complete units that passed the procedure/table gate.
    # An omitted intermediate step or last conditional is not optional.
    restored = []
    selected = set(ids)
    for row, quote in relevant:
        if not row.get("_claims"):
            restored.append((row, quote))
            continue
        if any(r is row for r, _ in restored):
            continue
        # Only reconstitute units from keys actually offered to the model.
        unit = [(k, part) for k, (r, part) in options.items() if r is row]
        if [part for _, part in unit] != row["_claims"]:
            reject("incomplete_procedure")
            continue
        restored.extend((row, part) for _, part in unit)
        if diagnostics is not None and row.get("_kind") == "procedure":
            last = max((i for i, (k, _) in enumerate(unit) if k in selected), default=-1)
            if last < 0 and any(options[k][0].get("_bundle") == row.get("_bundle") and
                                options[k][0]["_order"] > row["_order"] for k in ids):
                last = len(unit)-1
            diagnostics["restored_steps"] += sum(k not in selected for k, _ in unit)
            diagnostics["restored_trailing_steps"] += len(unit) - last - 1
    relevant = restored
    if not relevant:
        return unknown(language), []
    # Once the planner selected a specification table, preserve other
    # explicitly requested measurements from that same table.
    tables = [r for r, quote in relevant if "|" in quote and MEASURE.search(quote)]
    for row, quote in options.values():
        measurement = MEASURE.search(quote)
        if row in tables and measurement and (row, quote) not in relevant:
            requested = focus_for(row, terms(question))
            if requested & terms(measurement["label"] + " " + measurement["unit"]):
                relevant.append((row, quote))
    # A parent contributes only the prerequisite, never the entire
    # passage. Include isolated ordered checks but no unrelated siblings.
    for parent in rows:
        if not WARNING.search(parent["excerpt"]) or not parent["heading"]:
            continue
        family = [r for r in rows if r["id"] == parent["id"] and (
            r == parent or r["heading"].startswith(parent["heading"] + " / "))]
        if any(r in family for r, _ in relevant):
            ordered = []
            for row in family:
                for part in row["excerpt"].splitlines():
                    if (WARNING.match(part) or (row, part) in relevant or
                            (row != parent and len(row["excerpt"].splitlines()) == 1)):
                        ordered.append((row, part))
            relevant = ordered + [(r, q) for r, q in relevant if r not in family]
    if any(re.search(r"\[\d+\]", quote) for _, quote in relevant):
        return unknown(language), []
    if reading:
        relevant.sort(key=lambda pair: not pair[0].get("_before"))
    if reading and diagnostics is not None:
        diagnostics["recovery_ms"] = elapsed(recovery)
    partial = invalid > 0 or outcome == "partial" or missing_item(question, relevant)
    if extractive or "wording" not in plan:
        if diagnostics is not None:
            diagnostics.update(rendered_claims=len(relevant), documentary_claims=len(relevant))
        return render(relevant, language, partial)
    wording = plan["wording"]
    rewrites = {}
    if isinstance(wording, list) and len(wording) == len(ids):
        for k, text in zip(ids, wording):
            row, quote = options[k]
            rewrites[(row["id"], row["url"], quote)] = text
    else:
        reject("malformed_rewrites")
    # Preserve original ordering within each cited procedure regardless
    # of model ordering. Keep the model's order between independent sources.
    order = {}
    for row, quote in relevant:
        order.setdefault(row["id"], len(order))
    def position(pair):
        row, part = pair
        # Complete units already follow source order. Keep repeated actions
        # at their distinct positions using the stable sort.
        offset = 0 if row.get("_claims") else row["excerpt"].find(part)
        return order[row["id"]], row.get("_order", 0), offset
    relevant.sort(key=position)
    return compose(relevant, rewrites, question, language, diagnostics, partial)
