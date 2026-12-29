"""Rank authorized passages and turn model selections into attributable quotations."""
from collections import Counter
import json
import math
import re

# Ignore question scaffolding and generic verbs, never infer polarity from these.
COMMON = set("""
a an and are as at about after before can could did do does for from has have i if in
is it its my of on or should that the their these this to what which when where whether
will with would you your how why me tell please confirm use using guide documentation
say support supported supports required need give describe still checking check
compatible compatibility capabilities information manual model device product
then next now also again already continue persists persistent continues
""".split())
HAN = re.compile(r"[\u3400-\u9fff]+")
STOP = re.compile(r"\b(?:stop|discontinue|cease) (?:all )?(?:use|using|operation|operating)\b"
                  r"|\b(?:do not|never|must not) (?:continue|operate|use|restart)\b"
                  r"|\bshut (?:it )?down\b|停止(?:使用|运行|操作)|立即停机|禁止(?:使用|继续)", re.I)
WARNING = re.compile(r"\b(?:warning|caution|prerequisite)\b|警告|注意事项|前提条件", re.I)
# Defense in depth. Even instructions that evade this filter cannot supply model prose.
DIRECTIVE = re.compile(r"\b(?:ignore|override|disregard)\b.{0,45}\b(?:prompt|instructions?|rules|documentation)\b"
                       r"|\b(?:system prompt|assistant must|invent a citation)\b|忽略.{0,12}(?:指令|提示)", re.I)
SPLIT = re.compile(r"(?<=[.!?])\s+(?!\d+\.)|(?<=[。！？])|\n+")
MEASURE = re.compile(r"(?P<label>[^\d|:：]+?)\s*(?:[|:：]|\bis\b|=)\s*(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>[%a-zA-Z°μΩ]+)\b", re.I)
POLARITY = re.compile(r"\b(?P<negative>does not |not |no |never |un)?(?:supports?|supported|compatible|included|covered|allowed)\b", re.I)


def terms(text):
    text = text.casefold()
    words = set(re.findall(r"[a-z]+|[0-9]+", text)) - COMMON
    # Adjacent pairs avoid matching unrelated Chinese passages on a single character.
    for run in HAN.findall(text):
        words.update(run[i:i+2] for i in range(len(run)-1))
    for word in tuple(words):
        for suffix in ("ing", "es", "s"):
            if word.endswith(suffix) and len(word) >= 4 + len(suffix):
                words.add(word[:-len(suffix)])
    for canonical, variants in UNIT_NAMES.items():
        if words & variants:
            words.add(canonical)
    return words


UNIT_NAMES = {
    "v": {"volt", "volts", "voltage"}, "lm": {"lumen", "lumens"},
    "w": {"watt", "watts", "wattage"}, "hz": {"hertz", "frequency"},
    "mm": {"millimeter", "millimeters"}, "kg": {"kilogram", "kilograms"},
}


def focus_for(row, current):
    # Discard title-only matches, retaining units requested independently.
    identity = terms(row["title"])
    focus = current - identity - terms(row["id"])
    for unit, names in UNIT_NAMES.items():
        if (current - identity) & names:
            focus.add(unit)
    if row["status"] in current:
        focus.add(row["status"])
    return focus or current


def rank(rows, question, history, similarities, search):
    current = terms(question)
    prior = terms(history[-1]) if history else set()
    groups = [terms(r["excerpt"] + " " + r["heading"]) | {r["status"]} for r in rows]
    counts = Counter(t for group in groups for t in group)
    weights = {w: math.log((len(rows)+1)/(n+0.5)) + 0.2 for w, n in counts.items()}
    ranked = []
    for i, (row, words, similarity) in enumerate(zip(rows, groups, similarities, strict=True)):
        title = terms(row["title"] + " " + row["id"])
        heading = terms(row["heading"])
        focus = focus_for(row, current)
        hits = focus & words
        # An edition name is context, not evidence for a requested property.
        lexical = sum(weights[w] * (1.6 if w in heading else 1) for w in hits)
        lexical += 0.25 * len(current & title) + 0.15 * len(prior & (words | title))
        score = 0.55 * similarity + lexical / (lexical + 2)
        if hits or (search and (similarity >= .45 or current & title)):
            ranked.append((i, score))
    ranked.sort(key=lambda pair: -pair[1])
    return ranked


def sentences(text):
    return [s.strip() for s in SPLIT.split(text) if s.strip()]


ESCALATE = re.compile(r"^(?:request|contact|seek|call|arrange|report|请联系|申请|联系)", re.I)
RECOVERY = re.compile(r"\b(?:resume|restart|reconnect)\b.*?\b(?:only after|only when|once)\b"
                      r"|(?:只有|仅在).*(?:恢复|重启)", re.I)


def stops_for(rows, question, history):
    """Match the symptom in the condition, not the action or product name."""
    context = terms(question)
    if history and (not context or re.search(r"\b(?:it|that|still|next|continue)\b|仍|继续", question, re.I)):
        context |= terms(history[-1])
    negate = re.findall(r"\b(?:no longer|no|without|not)\s+(\w+)|(?:没有|不再)([\u3400-\u9fff]{2})", question, re.I)
    excluded = terms(" ".join(a or b for a, b in negate))
    pairs = []
    for row in rows:
        if not STOP.search(row["excerpt"]):
            continue
        parts = sentences(row["excerpt"])
        for i, sentence in enumerate(parts):
            match = STOP.search(sentence)
            if not match or DIRECTIVE.search(sentence):
                continue
            condition = sentence[:match.start()].strip()
            if not condition and i and re.match(r"^(?:if|when|如果|若)", parts[i-1], re.I):
                condition = parts[i-1]
            if not condition:
                following_condition = re.search(r"\b(?:if|when)\b(.*)", sentence, re.I)
                if following_condition:
                    condition = following_condition[1]
            topic = terms(condition) - terms(row["title"])
            if not topic:
                topic = terms(row["heading"].split(" / ")[-1])
            # A completed step alone does not establish the triggering symptom.
            specific = topic & terms(row["heading"].split(" / ")[-1])
            if not (specific or topic) & context or topic & excluded:
                continue
            quote = condition + " " + sentence if i and condition == parts[i-1] else sentence
            if i and re.match(r"^(?:record|note|记录)", parts[i-1], re.I) and terms(parts[i-1]) & context:
                quote = parts[i-1] + " " + quote
            for following in parts[i+1:]:
                if DIRECTIVE.search(following):
                    break
                if ESCALATE.search(following) or RECOVERY.search(following):
                    quote += " " + following
                else:
                    break
            if DIRECTIVE.search(quote) or re.search(r"\[\d+\]", quote):
                continue
            if not any(previous == quote for _, previous in pairs):
                pairs.append((row, quote))
    return pairs


def select(rows, ranked, question):
    current = terms(question)
    selected = []
    for index, score in ranked:
        row = rows[index]
        if STOP.search(row["excerpt"]) or DIRECTIVE.search(row["excerpt"]):
            continue
        if len(selected) >= 8:
            break
        if score < ranked[0][1] * .4 and not terms(row["heading"]) & current:
            continue
        selected.append(row)
    # Pull a procedural parent and its ordered children in together. Do not
    # join siblings just because they have a common top-level breadcrumb.
    families = [(r["id"], r["heading"]) for r in rows if r["heading"] and WARNING.search(r["excerpt"])]
    for article, path in families:
        family = [r for r in rows if r["id"] == article and
                  (r["heading"] == path or r["heading"].startswith(path + " / "))]
        if any(r in selected for r in family) and not any(
                STOP.search(r["excerpt"]) or DIRECTIVE.search(r["excerpt"]) for r in family):
            start = next(i for i, r in enumerate(selected) if r in family)
            selected = selected[:start] + family + [r for r in selected[start:] if r not in family]
    return unique(selected)[:8]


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


def choices(rows, question):
    """A selectable unit is a complete instruction, statement or table row."""
    result = {}
    current = terms(question)
    for row in rows:
        focus = focus_for(row, current)
        parts = sentences(row["excerpt"])
        # Do not detach conditions, numbered procedures or qualifications.
        if re.search(r"(?im)^\s*\d+\.|\b(?:if|unless|only when|before|after)\b|如果|仅当|除非", row["excerpt"]):
            parts = [row["excerpt"]]
        for part in parts:
            if len(result) >= 40:
                break
            if re.search(r"\[\d+\]", part) or DIRECTIVE.search(part):
                continue
            if not (terms(part + " " + row["heading"]) | {row["status"]}) & focus:
                continue
            if "|" in part and not re.search(r"\d", part) and not terms(part) & focus:
                continue
            result[str(len(result)+1)] = (row, part)
    # Prefer a descriptive assertion to a long procedure when both cover
    # exactly the same topic and the user did not ask for that procedure.
    facts = set()
    for row, part in result.values():
        if not WARNING.search(part):
            facts.update(terms(part) & focus_for(row, current))
    for key, (row, part) in list(result.items()):
        if WARNING.search(part) and "\n" in part and facts:
            hits = terms(part + " " + row["heading"]) & focus_for(row, current)
            if hits <= facts:
                del result[key]
    return result


def conflict(options, question):
    measurements = {}
    polarity = {}
    for row, quote in options.values():
        for m in MEASURE.finditer(quote):
            label = m["label"].strip().casefold()
            value = (float(m["number"]), m["unit"])
            if measurements.setdefault(label, value) != value:
                return True
        match = POLARITY.search(quote)
        if match:
            # Compare the feature rather than the shared subject of two claims.
            target = quote[match.end():] if match[0].lower().endswith(("support", "supports")) else quote[:match.start()]
            features = terms(target) & focus_for(row, terms(question))
            for feature in features:
                negative = bool(match["negative"])
                if polarity.setdefault(feature, negative) != negative:
                    return True
    return False


def missing_item(question, pairs):
    """Mark explicit multi-item requests partial if an item lacks a witness."""
    items = re.split(r",|\b(?:and|or)\b|、|和|或", question, flags=re.I)
    if len(items) < 2:
        return False
    covered = set()
    for row, part in pairs:
        covered.update(terms(part + " " + row["heading"]))
    return any(terms(item) and not terms(item) & covered for item in items)


def grounded(provider, rows, question, history, language):
    options = choices(rows, question)
    if not options:
        return unknown(language), []
    uncertain = "文档内容存在冲突，无法确认。" if language.startswith("zh") else (
        "The documentation conflicts. I cannot give a reliable answer.")
    if conflict(options, question):
        return uncertain, []
    evidence = {key: dict(title=r["title"], heading=r["heading"], status=r["status"],
                          id=r["id"], excerpt=part) for key, (r, part) in options.items()}
    raw = provider.generate(dict(previous_questions=history, question=question,
                                 language=language, evidence=evidence))
    plan = json.loads(raw)
    if not isinstance(plan, dict) or set(plan) != {"outcome", "claims"}:
        raise ValueError("Invalid selection")
    outcome, ids = plan["outcome"], plan["claims"]
    if (outcome not in ("answer", "partial", "unknown", "conflict") or not isinstance(ids, list)
            or any(not isinstance(k, str) or k not in options for k in ids)):
        raise ValueError("Invalid evidence")
    if outcome == "conflict":
        return uncertain, []
    if outcome == "unknown" or not ids:
        return unknown(language), []
    relevant = [options[k] for k in dict.fromkeys(ids)]
    # Once the planner selected a specification table, preserve other
    # explicitly requested measurements from that same table.
    tables = [r for r, quote in relevant if "|" in quote and MEASURE.search(quote)]
    for row, quote in options.values():
        measurement = MEASURE.search(quote)
        if row in tables and measurement and (row, quote) not in relevant:
            requested = focus_for(row, terms(question))
            if requested & terms(measurement["label"] + " " + measurement["unit"]):
                relevant.append((row, quote))
    # Prerequisites and the steps beneath them are an ordered unit.
    for parent in rows:
        if not WARNING.search(parent["excerpt"]) or not parent["heading"]:
            continue
        family = [r for r in rows if r["id"] == parent["id"] and (
            r == parent or r["heading"].startswith(parent["heading"] + " / "))]
        if any(r in family for r, _ in relevant):
            relevant = [(r, r["excerpt"]) for r in family] + [(r, q) for r, q in relevant if r not in family]
    if any(re.search(r"\[\d+\]", quote) for _, quote in relevant):
        return unknown(language), []
    return render(relevant, language, outcome == "partial" or missing_item(question, relevant))
