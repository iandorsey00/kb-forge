"""Select an article, then build a bounded reading copy and verifiable claim keys."""
from collections import defaultdict
from dataclasses import replace
import re

from . import catalog, coverage
from .diagnostics import checkpoint, reject, stage
from .evidence import (choices, documentary_facts, grounded, render, resolve_conflict,
                       statements, unknown, unique)
from .procedures import CONSOLE, allowed_operation, fragments, narrow
from .safety import DIRECTIVE, STOP, WARNING, safety_shutdown, stops_for
from .summaries import SECRET, clean
from .topics import terms
from .synthesis import ACTION
from .units import (ESCALATION, INTERNAL, LEAD, NUMBER, SINGLE, TESTED, anchored, evidence_unit,
                    numbered)

OUTLINE = re.compile(r"^(?:preparation|prerequisites?|steps?|instructions|procedure|checks?|validation|verification|escalation|troubleshooting|setup|准备|步骤|检查|验证|前提条件|升级处理)\b", re.I)
BULLET = re.compile(r"(?m)^\s*(?:[-*•]|\(?\d+\)|\[\d+\])\s+")
SERVICE = re.compile(r"\b(?:debug menu|technician.only|internal repair|maintenance mode)\b|调试菜单|内部维修", re.I)


def sections(doc, ordinal):
    """Read the edition, independent of embedding passage boundaries."""
    from . import blocks
    for section in doc["sections"]:
        for heading, body in blocks(section["heading"], section["text"]):
            if not body.strip():
                continue
            # Never close a gap by deleting an unsafe step in a numbered list.
            unsafe = (DIRECTIVE.search(heading) or SECRET.search(heading) or SECRET.search(body)
                      or any(DIRECTIVE.search(line) and (NUMBER.match(line) or BULLET.match(line))
                             for line in body.splitlines()))
            yield dict(id=doc["id"], title=clean(doc["title"]), heading=clean(heading),
                       status=doc["status"], language=doc["language"], revision=doc["revision"],
                       url=section["url"], excerpt="" if unsafe else clean(body),
                       products=[clean(p) for p in doc.get("products", []) if isinstance(p,str) and clean(p)],
                       _ordinal=ordinal, _article=True)


PROPERTY = re.compile(r"\b(?:supports?|compatible|compatibility|eligible|warranty|minimum|requires?|required|need)\b|支持|兼容|保修|必须|需要", re.I)
WITNESS = re.compile(r"\b(?:support\w*|compatible|eligible|warranty|minimum|must|requires?|required|optional|without|needs?|only)\b|支持|兼容|保修|必须|需要|可选", re.I)
HOW = re.compile(r"\bhow (?:do|can|to|should)|如何|怎样", re.I)


def addresses(question, text):
    """A worked example or an unrelated matrix cannot establish a requirement."""
    if not PROPERTY.search(question) or HOW.search(question):
        return True
    if not WITNESS.search(text) or TESTED.search(text):
        return False
    if re.search(r"\b(?:must|minimum|require\w*|need)\b|必须|需要", question, re.I):
        if not re.search(r"\b(?:must|minimum|require\w*|needs?|optional|without)\b|必须|需要|可选", text, re.I):
            return False
    return True


def list_copy(text):
    """Recover an imported list only when the whole block has procedural syntax."""
    if NUMBER.search(text) or "|" in text:
        return text
    if BULLET.search(text):
        markers = iter(range(1, len(text)+1))
        return BULLET.sub(lambda _: f"{next(markers)}. ", text)
    parts = list(fragments(text))
    start = 0
    while start < len(parts) and (WARNING.match(parts[start]) or LEAD.match(parts[start])):
        start += 1
    if len(parts) - start < 2 or not all(ACTION.match(part) or ESCALATION.match(part)
                                         for part in parts[start:]):
        return text
    return "\n".join(parts[:start]+[f"{i}. {part}" for i,part in enumerate(parts[start:],1)])


def procedure(family, plan):
    """Cross-section procedures are all-or-nothing. Keep the actual URL per step."""
    q = plan.focus
    single = SINGLE.search(q)
    target = int(single[1] or single[2]) if single else None
    result = []
    numbered_sections = 0
    for row in family:
        body = row["excerpt"]
        if (INTERNAL.search(body) or TESTED.search(body) or DIRECTIVE.search(body)
                or CONSOLE.search(body) and not CONSOLE.search(q)
                or re.search(r"\[\d+\]", body)):
            return []
        steps = list(NUMBER.finditer(body))
        if steps:
            numbered_sections += 1
            if [int(s[1]) for s in steps] != list(range(1,len(steps)+1)):
                return []
            parts = numbered(row, body, steps, plan.task, q)
        else:
            parts = [s.strip() for s in body.splitlines() if s.strip()]
            if not all(allowed_operation(q, line) for line in parts):
                return []
            if target:
                parts = [line for line in parts if WARNING.match(line)]
                if not parts:
                    continue
        if not parts or any(not line or line.endswith(("…", "...", ":", "：")) for line in parts):
            return []
        result.append(dict(row, _claims=parts, _kind="procedure", _bundle=(family[0]["_order"], root_of(row))))
    if target and numbered_sections != 1:
        return []
    return result


def root_of(row):
    path = row["heading"].split(" / ")
    return " / ".join(path[:-1]) if OUTLINE.match(path[-1]) else row["heading"]


def prepare(doc, ordinal, plan, budget):
    q = plan.focus
    focus = terms(q)
    target = catalog.codes(q)
    source = list(sections(doc, ordinal))
    if DIRECTIVE.search(doc["title"]) or DIRECTIVE.search(" ".join(doc.get("products", []))):
        return [], [], False
    rows, reading = [], []
    blocked = set()
    for i, r in enumerate(source):
        body, heading = r["excerpt"], r["heading"]
        local = heading + " " + body
        if not body or STOP.search(body) or safety_shutdown(body):
            blocked.add(root_of(r))
            continue
        if (CONSOLE.search(r["title"]+" "+heading) and not CONSOLE.search(q)
                or SERVICE.search(local) and not SERVICE.search(q)
                or INTERNAL.search(heading) and not INTERNAL.search(q)
                or not allowed_operation(q, heading)):
            blocked.add(root_of(r))
            continue
        models = catalog.codes(heading)
        if target and models and not models & target:
            blocked.add(root_of(r))
            continue
        labels = catalog.codes(r["title"] + " " + " ".join(r["products"]))
        if target and labels and not labels & target:
            if not target & catalog.codes(local):
                blocked.add(root_of(r))
                continue
            r["products"] = [m[0] for m in catalog.CODE.finditer(local) if catalog.codes(m[0]) & target]
        elif not r["products"] and labels and len(r["title"]) < 60:
            r["products"] = [r["title"]]
        r["_order"] = ordinal*100000+i
        reading.append((heading, body))
        rows.append(r)
    if not rows:
        return [], [], False
    # Keep children of one operation together even when the author used
    # multiple headings. Do not move a validation or escalation on its own.
    groups = defaultdict(list)
    for r in rows:
        groups[root_of(r)].append(r)
    limited = sum(len(h)+len(t)+10 for h,t in reading) > budget
    if limited:
        reading = []
    result = []
    for root, family in sorted(groups.items(), key=lambda item: -len(terms(item[0]) & focus)):
        if root in blocked:
            reject("incomplete_procedure")
            continue
        label = root or doc["title"]
        text = "\n".join(r["excerpt"] for r in family)
        if limited:
            size = len(text) + sum(len(r["heading"])+12 for r in family)
            if size > budget:
                reject("oversize_group")
                continue
            if any(ESCALATION.match(NUMBER.sub("", line)) for line in text.splitlines()) or re.search(
                    r"\b(?:escalate|request inspection|contact support|return authorization)\b|报修|联系技术支持", text, re.I):
                # Do not independently recommend escalation from partial context.
                reject("partial_escalation")
                continue
            reading.extend((r["heading"], r["excerpt"]) for r in family)
            budget -= size
        anchor = anchored(label, plan.task, q)
        subject = anchored(doc["title"], plan.task, q)
        generic = not root or OUTLINE.match(root)
        score = terms(label + " " + text) & focus
        if not (anchor or score or generic and subject):
            continue
        if not anchor and not plan.task and len(terms(label) & focus) >= 2 and HOW.search(q):
            anchor = True
        if not anchor and generic and subject:
            label = doc["title"]
            anchor = True
        if not addresses(plan.original, text):
            reject("unproven_property")
            continue
        if len(family) > 1 and anchor and any(OUTLINE.match(r["heading"].split(" / ")[-1]) for r in family):
            parts = procedure(family, plan)
            if not parts:
                reject("incomplete_procedure")
            result.extend(parts)
            continue
        for row in family:
            r = dict(row)
            if generic and subject:
                r["heading"] = label + " / " + row["heading"]
            body = r["excerpt"]
            if not addresses(plan.original, body):
                continue
            if TESTED.search(r["heading"]) and not TESTED.search(q):
                continue
            if anchor:
                body = r["excerpt"] = list_copy(body)
            # The older unit checker uses literal model spellings. Supply
            # the documentary spelling of an already confirmed equivalent.
            spelling = {next(iter(catalog.codes(m[0]))):m[0] for m in catalog.CODE.finditer(body)
                        if catalog.codes(m[0]) & target}
            aligned = catalog.CODE.sub(lambda m: spelling.get(next(iter(catalog.codes(m[0])), ""), m[0]), q)
            unit = evidence_unit(r, replace(plan, focus=aligned))
            if unit is False:
                reject("inapplicable")
                continue
            if unit is None:
                if NUMBER.search(body):
                    # Do not make isolated numbered fragments selectable.
                    if not (len(terms(label) & focus) >= 2 and not plan.task
                            or generic and anchored(body, plan.task, q)):
                        continue
                    parts = numbered(r, body, list(NUMBER.finditer(body)), plan.task, q)
                    unit = dict(r, _claims=parts, _kind="procedure") if parts else None
                else:
                    unit = narrow(r, q)
            if unit and unit.get("_kind") == "procedure" and any(
                    catalog.codes(line) and not catalog.codes(line) & target and
                    any(re.split(r"\d", code)[0] == re.split(r"\d", name)[0]
                        for code in catalog.codes(line) for name in target)
                    for line in unit["_claims"]):
                reject("model_mismatch")
                continue
            if unit and statements(unit, focus, q):
                result.append(dict(unit, heading=row["heading"]))
    return unique(sorted(result, key=lambda r:r["_order"])), reading, limited


def answer(engine, docs, scope, language, question, history, plan, rows, vectors, boosts, data, extractive, trace):
    stop = stops_for(rows, question, history)
    if stop:
        data.update(path="safety", safety_reason="applicable_conditional_stop")
        return render(stop, language)
    hints = {}
    if engine.catalog:
        try:
            snap = engine.catalog.snapshot(docs, scope, language)
            hints, _, stats = engine.catalog.lookup(snap, prune=True)
            data.update(summary_hits=len(hints), summary_misses=stats["eligible"]-len(hints))
        except Exception:
            reject("summary_unavailable")
    keys, menu = catalog.menu(rows, plan, history, vectors, boosts, hints, data)
    if trace is not None:
        trace["candidates"] = keys
    stage("select")
    chosen = catalog.choose(engine.provider, plan, history, menu, keys, language, data)
    data["selected_articles"] = len(chosen)
    if not chosen:
        data["abstention"] = data.get("selection_outcome", "no_candidates")
        if data["abstention"] == "clarify":
            return ("您使用的是哪种型号？" if language.startswith("zh") else "Which model are you using?"), []
        return unknown(language), []
    stage("read")
    editions = {d["id"]:d for d in docs if d["language"] == language and
                (d["status"] == "published" or scope == "review" and d["status"] == "draft")}
    ordinals = {r["id"]:r["_ordinal"] for r in rows}
    data["primary_rank"] = keys.index(chosen[0])+1
    if trace is not None:
        trace["proposed_articles"] = chosen
    # Independent conflict detection across equally scoped documentary facts.
    witnesses = [r for r in rows if r["title"] == editions[chosen[0]]["title"] and not SECRET.search(r["excerpt"]) and
                 r["id"] in keys and not NUMBER.search(r["excerpt"]) and
                 not STOP.search(r["excerpt"]) and not DIRECTIVE.search(r["excerpt"]) and
                 allowed_operation(plan.focus, r["excerpt"])]
    options = choices(witnesses, plan.focus)
    facts = documentary_facts(options, plan.focus)
    if any(len(v)>1 for v in facts.values()):
        data.update(path="conflict")
        return resolve_conflict(options, facts, plan.focus, language, data)
    budget = getattr(engine.provider, "context", 8192) - 2100 - len(question) - sum(map(len, history))
    primary = chosen[0]
    selected, context, limited = prepare(editions[primary], ordinals[primary], plan, budget)
    reading = []

    def include(parts, sections):
        reading.append(dict(title=parts[0]["title"], status=parts[0]["status"],
                            products=parts[0]["products"], sections=sections))

    if selected:
        include(selected, context)
        remaining = budget - sum(len(h)+len(t)+10 for h,t in context)
        extra = coverage.supplement(plan, keys, chosen, selected, editions, ordinals,
                                    remaining, prepare, data)
        if extra:
            selected.extend(extra)
            include(extra, [(r["heading"],r["excerpt"]) for r in extra])
        elif len(chosen) == 2 and not data["requested_categories"] and remaining > 0:
            # Preserve established, explicitly requested alternatives outside
            # the category vocabulary. Never shrink the primary to fit them.
            other = chosen[1]
            parts, context, cut = prepare(editions[other], ordinals[other], plan, remaining)
            if parts and not cut:
                selected.extend(parts)
                include(parts, context)
    final = list(dict.fromkeys(r["id"] for r in selected))
    data["selected_articles"] = len(final)
    if trace is not None:
        trace["selected"] = final
    data.update(selected_sections=len(selected), partial_context=limited,
                reading_chars=sum(len(h)+len(t) for d in reading for h,t in d["sections"]))
    if not selected:
        data["abstention"] = "context_limit" if limited else "evidence"
        if limited:
            return ("无法在上下文限制内核实完整步骤。" if language.startswith("zh")
                    else "I could not verify a complete procedure within the available context."), []
        return unknown(language), []
    checkpoint()
    if catalog.codes(plan.focus):
        for row in selected:
            row["_requested_codes"] = catalog.codes(plan.focus)
    data["style"] = engine.style
    stage("write")
    answer, sources = grounded(engine.provider, selected, question, history, language, data,
                               extractive, plan.focus, reading=reading, style=engine.style, trace=trace)
    checkpoint()
    if sources:
        data["path"] = "selection"
        if limited:
            answer += "\n" + ("仅能核实部分文档。" if language.startswith("zh") else
                              "Only part of the documentation could be verified.")
    else:
        data["abstention"] = "validation"
    return answer, sources
