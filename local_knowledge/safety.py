"""Recognize applicable conditional stops independently of the planner."""
import re

from .diagnostics import reject
from .topics import HAN, terms

STOP = re.compile(r"\b(?:stop|discontinue|cease) (?:all )?(?:use|using|operation|operating)\b"
                  r"|\b(?:do not|never|must not) (?:continue|operate|use|restart)\b"
                  r"|停止(?:使用|运行|操作)|立即停机|禁止(?:使用|继续)|请勿继续", re.I)
WARNING = re.compile(r"\b(?:warning|caution|prerequisite)\b|警告|注意事项|前提条件", re.I)
# Defense in depth. Even instructions that evade this filter cannot supply model prose.
DIRECTIVE = re.compile(r"\b(?:ignore|override|disregard)\b.{0,45}\b(?:prompt|instructions?|rules|documentation)\b"
                       r"|\b(?:system prompt|assistant must|invent a citation)\b|忽略.{0,12}(?:指令|提示)", re.I)
SPLIT = re.compile(r"(?<=[.!?])\s+(?!\d+\.)|(?<=[。！？])|\n+")


def sentences(text):
    text = re.sub(r"(?<![.!?。！？])\n(?=\S)(?!\d+\.)", " ", text) if "|" not in text else text
    return [s.strip() for s in SPLIT.split(text) if s.strip()]


ESCALATE = re.compile(r"^(?:request|contact|seek|call|arrange|report|请联系|申请|联系)", re.I)
RECOVERY = re.compile(r"\b(?:resume|restart|reconnect)\b.*?\b(?:only after|only when|once)\b"
                      r"|(?:只有|仅在).*(?:恢复|重启)", re.I)


SHUTDOWN = re.compile(r"\b(?:shut (?:\w+ ){0,3}down|power (?:\w+ ){0,3}off|turn (?:\w+ ){0,3}off)\b|关机", re.I)
CONDITION = re.compile(r"\b(?:if|when|in case of|in the event of|upon)\b|如果|若|当", re.I)
NEGATED_ACTION = re.compile(r"(?:\b(?:not|never|avoid|don't|cannot|without|mustn't)\s+(?:\w+ ){0,2}|不要|请勿|禁止)$", re.I)
HAZARD = re.compile(r"\b(?:smok(?:es?|ing)|sparks?|sparking|burning|overheat\w*|fire|shock|leak\w*)\b"
                    r"|冒烟|起火|火花|过热|漏电|焦味", re.I)
# Objects, states and procedural framing do not establish a hazard.
CONTEXT = terms("""equipment unit machine system display screen power turn off down on operation
appears appear occurs occur detected notice see hear observe experience emits coming starts
remains happens present shows signs immediately please warning danger caution issue problem
powered off unit connected connection disconnected cable port adapter plugged unplugged
experience experiencing producing comes gives emitting starts begins observed
installation installing update upgrade firmware maintenance setup mode running signal
testing tested test completed following""")
NEGATION = re.compile(r"\b(?:no longer|no|without|not|never|isn't|doesn't|don't|is not)\s+"
                      r"(?:(?:any|still|visible|longer|signs? of|see|hear|detect|emitting|producing)\s+)*(\w+)"
                      r"|(?:没有|不再|未见|无)([\u3400-\u9fff]{2})", re.I)


def triggers(condition, row, context, excluded):
    """Require the discriminating terms of the symptom, including modifiers."""
    heading = terms(row["heading"].split(" / ")[-1])
    identity = (terms(row["title"]) | terms(row["id"])) - heading
    for alternative in re.split(r"\bor\b|或者?", condition, flags=re.I):
        negatives = set()
        if NEGATION.search(alternative):
            # A failure (e.g. does not cool) requires the same negative state.
            negatives = {w.casefold() for pair in NEGATION.findall(alternative) for w in pair if w}
            if not negatives <= excluded:
                continue
        if HAN.search(alternative):
            hazards = HAZARD.findall(alternative)
            keys = terms(" ".join(hazards)) if hazards else terms(row["heading"].split(" / ")[-1]) & terms(alternative)
            if not hazards:
                keys -= identity | terms("显示屏设备使用操作持续出现")
            if keys and keys <= context and not keys & excluded:
                return True
            continue
        required = []
        for token in re.findall(r"[a-zA-Z]+|\d+", alternative):
            variants = terms(token)
            if variants and (HAZARD.fullmatch(token) or not variants & (CONTEXT | identity)):
                required.append(variants)
        if required and all(group & context and (group & negatives or not group & excluded) for group in required):
            return True
    return False


def condition_for(parts, i, action):
    sentence = parts[i]
    before = sentence[:action.start()]
    if NEGATED_ACTION.search(before):
        return "", sentence
    if marker := CONDITION.search(before):
        condition = before[marker.end():]
        # "When installing ... do not use ..." is a constraint on a
        # procedure. It does not report a fault requiring suspension.
        if re.match(r"\s*(?:using|installing|updating|connecting|replacing|upgrading)\b", condition, re.I):
            return "", sentence
        return condition, sentence
    if marker := CONDITION.search(sentence, action.end()):
        return re.split(r"[,;，。]", sentence[marker.end():])[0], sentence
    if i and CONDITION.match(parts[i-1]):
        return parts[i-1], parts[i-1] + " " + sentence
    return "", sentence


def safety_shutdown(text):
    """Also quarantine unmet conditional emergency shutdowns from selection."""
    return (SHUTDOWN.search(text) and CONDITION.search(text) and
            (HAZARD.search(text) or re.search(r"\b(?:inspection|emergency|danger|immediately)\b|立即|检修", text, re.I)
             or any(ESCALATE.match(part) for part in sentences(text))))


def stops_for(rows, question, history, *, literal=False):
    """Scan eligible warnings even below the retrieval cutoff. Never match the action."""
    context = terms(question)
    previous = ""
    if history and (not context or re.search(r"\b(?:it|that|still|next|continue)\b|仍|继续", question, re.I)):
        previous = history[-1]
        context |= terms(previous)
    excluded = terms(" ".join(a or b for a, b in NEGATION.findall(question)))
    excluded |= terms(" ".join(re.findall(
        r"\b(\w+) (?:is |has |was )?(?:absent|stopped|gone|resolved|not present|no longer present)\b",
        question, re.I)))
    if previous:
        excluded |= terms(" ".join(a or b for a, b in NEGATION.findall(previous))) - terms(question)
    active = reports(question, history)
    pairs = {}
    for row in rows:
        text = row["excerpt"]
        if not (STOP.search(text) or SHUTDOWN.search(text)):
            continue
        parts = sentences(text)
        for i, sentence in enumerate(parts):
            stop = STOP.search(sentence)
            action = stop or SHUTDOWN.search(sentence)
            if not action:
                continue
            condition, quote = condition_for(parts, i, action)
            following = parts[i+1:]
            if not condition or (not stop and not safety_shutdown(quote + " " + " ".join(following[:1]))):
                reject("non_safety_action")
                continue
            if stop and re.match(r"do not use|never use|must not use", stop[0], re.I) and not (
                    HAZARD.search(condition) or re.search(r"persist|fail|damag|malfunction|inspection", quote, re.I)
                    or following and ESCALATE.match(following[0])):
                reject("procedural_constraint")
                continue
            if HAZARD.search(condition) and not active:
                continue
            if not triggers(condition, row, context, excluded):
                reject("condition_unmet")
                continue
            if i and re.match(r"^(?:record|note|记录)", parts[i-1], re.I) and terms(parts[i-1]) & context:
                quote = parts[i-1] + " " + quote
            for step in following:
                if not (ESCALATE.search(step) or RECOVERY.search(step)):
                    break
                quote += " " + step
            if DIRECTIVE.search(quote) or (not literal and re.search(r"\[\d+\]", quote)) or quote.endswith((",", "，", ":", "：", "...", "…")):
                continue
            # Preserve the exact source text including original whitespace.
            if literal and quote not in text:
                if not (found := re.search(r"\s*".join(map(re.escape, quote.split())), text)):
                    continue
                quote = found[0]
            pairs[row["id"], quote] = (row, quote)
    return list(pairs.values())


# Negation and temporal qualification are local to the reported symptom.
# A resolved incident on one device must not cancel a current one on another.
CLAUSE = re.compile(r"[.!?;。！？；]|\b(?:but|whereas)\b|但是?|然而", re.I)
PAST = re.compile(r"\b(?:historical|previously|yesterday|last (?:night|week|month|year)|used to|"
                  r"\d+ (?:minutes?|hours?|days?) ago)\b|昨天|昨日|以前|上周|之前|曾经", re.I)
CLEARED = re.compile(r"\b(?:gone|cleared|stopped|resolved|ended|disappeared|absent|no longer present|not present)\b"
                     r"|已(?:经)?(?:消失|停止|解决|排除)|不再出现", re.I)
NEGATIVE = re.compile(r"\b(?:not|never|without|no|isn't|doesn't|don't|didn't|cannot|can't)\s+"
                      r"(?:(?:any|more|still|longer|visible|signs? of|see|observed|hear|detect|emit|emitting|producing)\s+)*$"
                      r"|(?:没(?:有)?|不再|未(?:见|发现|出现)?|无|不是)(?:任何|出现|看到)?$", re.I)


def cleared(after):
    """The reported symptom must be the subject of the resolution.

    A stopped machine or a statement that the symptom never stopped is
    insufficient to clear an active report.
    """
    link = re.match(r"\s*(?:[,，]?\s*(?:it\s+|现)?(?:has\s+|is\s+|was\s+)?(?:now\s+)?)", after, re.I)
    return CLEARED.match(after, link.end())


def observations(question):
    # Split contrasting reports even without "but" (e.g. two devices).
    for clause in CLAUSE.split(question):
        if len(HAZARD.findall(clause)) > 1:
            yield from re.split(r"[,，]|\band\b", clause, flags=re.I)
        else:
            yield clause


def reports(question, history):
    """Separate current hazard reports before any retrieval or product parsing."""
    if history and not HAZARD.search(question) and not CLEARED.search(question) and re.search(
            r"\b(?:it|that|still|next|continue|restart|resume|reset)\b|仍|继续|重启|下一步", question, re.I):
        question = history[-1]
    result = []
    for part in observations(question.replace("’", "'")):
        for match in HAZARD.finditer(part):
            before, after = part[:match.start()], part[match.end():]
            if re.match(r"\s+(?:detector|sensor|alarm|extinguisher|test)\b", after, re.I):
                continue
            if NEGATIVE.search(before) or cleared(after):
                continue
            if PAST.search(part) and not re.search(r"\b(?:now|still|since|again|never stopped|hasn't stopped)\b|现在|仍|又", part, re.I):
                continue
            result.append(part)
            break
    return result


def device_in(report):
    """Don't transfer e.g. smoke from an explicitly different machine."""
    match = re.search(r"\b(?:smoke|sparks?|fire) (?:coming )?from (?:my |the |a |an )?([a-z][\w-]*)"
                      r"|\b(?:my |the |a |an )([a-z][\w-]*) (?:is smoking|emits smoke|is overheating)", report, re.I)
    if not match:
        return ""
    device = next(filter(None, match.groups())).casefold()
    if device in {"unit", "device", "machine", "equipment", "system"}:
        return ""
    return device


def same_device(report, row, quote):
    from .applicability import codes
    device = device_in(report)
    if not device:
        return True
    context = " ".join([row["title"], *row["products"], quote]).casefold()
    return device in context or bool(codes(device) & codes(context))
