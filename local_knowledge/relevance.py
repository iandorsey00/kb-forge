"""Structural support for scope questions and review conditions in a single edition.

Return original spans, in document order. Neither a matching title nor a writer
selection is sufficient to establish applicability or an authorization chain.
"""
import re
from typing import NamedTuple

from . import applicability as products
from .synthesis import ACTION
from .topics import terms


DEPENDENCY = re.compile(r"\b(?:warn\w*|caution|danger|before|prerequisite\w*|required|must|only|unless|"
                        r"applies|apply|excludes?|supports?|resolution|validation|verify|confirm|escalat\w*|after|if|except|limitation\w*)\b"
                        r"|适用|排除|警告|注意|禁止|先|仅|必须|如果|若|前提|准备|解决|确认|验证|限制", re.I)


def documented_function(span, focus, *, component=frozenset()):
    """Require a statement about the component, not just its presence in setup."""
    if span["kind"] not in ("paragraph", "pdf", "table"):
        return False
    for sentence in re.split(r"(?<=[.!?。！？])\s*", span["text"]):
        # An explicit pronoun may inherit its subject from the heading path.
        # A setting, color or installation imperative is still not a function.
        if not focus.intersection(terms(sentence)) or not component <= terms(sentence):
            if (focus and (component or focus) <= terms(span["heading"]) and re.match(
                    r"(?:it (?:is used to|is designed to|[a-z]{3,}s)\s|(?:它|该部件)?(?:用于|负责|传输|发送|接收))",
                    sentence, re.I) and not re.search(r"\b(?:both|together|combined)\b|同时|共同|组合", sentence, re.I)):
                return True
            continue
        if re.search(r"\b(?:both|together|combination|pair of)\b|同时|共同|组合", sentence, re.I):
            continue
        # The component must be the subject of a relationship. A label,
        # physical description or installation imperative isn't a function.
        if re.search(r"\b(?:purpose|function|role) of .+? is |用途|用于|负责|作用|传输|发送|接收|控制|实现", sentence, re.I):
            return True
        for predicate in re.finditer(r"\b(?:is (?:used|designed) (?:to|for)|is for|can|will|[a-z]{3,}s)\s+", sentence, re.I):
            subject = sentence[:predicate.start()]
            if (focus.intersection(terms(subject)) and component <= terms(subject)
                    and not re.search(r"\b(?:and|with|to)\b", subject, re.I)
                    and not re.match(r"(?:connect|plug|insert|attach|use|fit)\b", subject, re.I)):
                return True
    return False


SCOPE_QUESTION = re.compile(
    r"\b(?:which|what)\s+(?:\w+\s+)?(?:products?|models?|variants?|devices?|units?|families)\b"
    r"|\b(?:applicability|compatible with|compatibility of|appl(?:y|ies) to which)\b"
    r"|(?:哪些|哪种|哪款|什么)(?:设备|产品|型号|机型)|适用范围|兼容性", re.I)
SCOPE_WORDS = terms("which products models variants devices units families can use this procedure "
                    "applies apply applicable applicability compatible compatibility supports instructions")
POSITIVE = re.compile(
    r"\b(?:applies (?:only )?to|(?:is |are )?compatible with|supports)\b|"
    r"\b(?:supported|applicable|compatible) (?:models?|devices?|products?)\s*[:：]|"
    r"适用于|兼容|支持|适用(?:产品|机型|型号)[:：]", re.I)
PASSIVE = re.compile(r"(.+?)\s+(?:is|are) (?:supported|compatible|covered)$", re.I)
SCOPE_HEADING = re.compile(r"(?:supported|compatible|applicable) (?:products|models|devices)"
                           r"|compatibility|applicability|适用(?:产品|机型|型号|范围)|兼容性", re.I)
QUALIFICATION = re.compile(
    r"^(?:only\b|unless\b|requires?\b|provided that\b|if\b|when\b|except\b|"
    r"warning\b|caution\b|limited to\b|仅|只限|前提|必须|如果|若|警告|注意)|"
    r"\b(?:required|prerequisite|prohibited|must|never)\b|禁止", re.I)
EXAMPLE = re.compile(r"\b(?:test(?:s|ed|ing)?|example|trial|compar\w*|unlike)\b|测试|示例|比较|对比", re.I)


def scope_subject(question):
    # Remove question words before forming Chinese bigrams across the subject.
    subject = re.sub(r"适用于?|兼容性?|支持|哪些|哪种|哪款|什么|设备|产品|型号|机型|"
                     r"可以|使用|范围|此|这个|该|的|能", " ", question)
    return terms(subject) - SCOPE_WORDS


class Scope(NamedTuple):
    positive: bool
    negative: bool
    mismatch: bool


def applicability_text(span, edition):
    """Bind explicit scope predicates to their objects, never to incidental codes."""
    named = products.labels(edition)
    declared = products.codes(" ".join(named))
    context = terms(edition["title"] + " " + span["heading"]) | SCOPE_WORDS
    positive = negative = mismatch = False
    for part in re.split(r"[.!?。！？;；\n]", span["text"]):
        # Keep "except B" in the display text without counting B as supported.
        excluded = products.EXCEPT.search(part) or products.DENIED.search(part)
        if excluded:
            negative = True
            part = part[:excluded.start()]
        part = part.strip().casefold()
        if not part or EXAMPLE.search(part):
            continue
        if match := POSITIVE.search(part):
            if terms(part[:match.start()]) - context:
                continue  # applicability of a different subject, e.g. an accessory
            target = part[match.end():].strip()
        elif match := PASSIVE.fullmatch(part):
            target = match[1]
        elif span["path"] and SCOPE_HEADING.fullmatch(span["path"][-1]) and part in named:
            target = part
        else:
            continue
        target = re.sub(r"^(?:the |models? |only |仅)", "", target)
        label = any(target.startswith(n) and products.mentions(n, target) for n in named)
        codes = products.requested(target, declared)
        if not label and not codes:
            continue
        # A bare code may stand for the declared product. A different family
        # with the very same code does not inherit that authorization.
        bare = products.CODE.match(target)
        if named and not label and not (bare and products.codes(bare[0]) & declared):
            mismatch = True
        if declared and codes - declared:
            mismatch = True
        positive = True
    return Scope(positive, negative, mismatch)


def scope_answer(question, edition, evidence, selected, facts):
    """Return only scope clauses associated with the selected text or its subject."""
    subject = scope_subject(question)
    context = terms(" ".join([edition["title"], *edition["products"]]))
    spans = list(evidence.values())
    anchors = set()
    for s in spans:
        if not facts[s["key"]].positive:
            continue
        if subject - (context | terms(s["heading"] + " " + s["text"])):
            continue
        # A procedure selection can point back to its governing qualification.
        # Do not rescue a completely unrelated selection in the same article.
        for other in selected.values():
            if s["anchor"] != other["anchor"] and s["anchor"] not in other["anchors"]:
                continue
            fact = facts[other["key"]]
            step = other.get("lists") or ACTION.match(other["text"])
            if fact.positive or fact.negative or (step and subject & terms(other["text"])):
                anchors.add(s["anchor"])
    if not anchors:
        stated = any(f.positive for f in facts.values())
        return [], "insufficient_subject_support" if stated else "missing_applicability"
    if len(anchors) != 1:
        return [], "ambiguous_dependency"
    group = []
    for s in spans:
        fact = facts[s["key"]]
        if s["anchor"] in anchors:
            if fact.positive or fact.negative:
                group.append(s)
            elif QUALIFICATION.search(s["text"]):
                # A separately authored prerequisite may limit the scope.
                # Do not present an isolated action from a conditional list.
                if s.get("lists") or ACTION.match(s["text"]):
                    return [], "incomplete_dependency"
                group.append(s)
        elif fact.negative:
            # Only an explicitly linked or subordinate restriction belongs
            # with the scope. Never silently drop a separate exclusion.
            linked = any(s["anchor"] in parent["refs"] for parent in spans if parent["anchor"] in anchors)
            if fact.positive or not (linked or anchors.intersection(s["anchors"])):
                return [], "ambiguous_dependency"
            group.append(s)
    if any(set(s["refs"]) - {a for t in group for a in t["anchors"]} for s in group):
        return [], "incomplete_dependency"
    return group, ""


DECISION = re.compile(r"\b(?:repair|replacement|warranty|claim|rma|refund)\b|维修|更换|换货|保修|索赔", re.I)
REVIEW = re.compile(r"\b(?:checks?|review|validation|approval|authorization|eligibility|criteria)\b|检查|审核|批准|授权", re.I)
AUTHORITY = re.compile(r"\b(?:authori[sz]ed|reviewer|approval|human review)\b|授权|审核员|批准", re.I)
CONDITION = re.compile(r"\b(?:if|when|unless|after|before|until|only)\b|如果|若|之后|之前|仅", re.I)


def depends_on(previous, following):
    """Bind a condition to its checked object, not to a common test result."""
    if not CONDITION.match(following):
        return False
    # "Check the cover for damage" supplies the cover, not any damaged object.
    action = re.split(r"[,，]", previous)[-1]
    action = re.split(r"\bfor\b|是否|有无", action, maxsplit=1, flags=re.I)[0]
    condition = re.split(r"[,，.。]", following, maxsplit=1)[0]
    condition = CONDITION.sub("", condition, count=1).strip()
    if re.search(r"[\u3400-\u9fff]", condition):
        obj = re.sub(r"^(?:请|先|检查|记录|执行|测量)+", "", action).rstrip("。")
        return len(obj) >= 2 and obj in condition
    # "If streaks remain after the blank scan" refers to the prior scan.
    obj = re.split(r"\bafter\b", condition, flags=re.I)[-1]
    obj = re.split(r"\b(?:is|are|has|have|shows?|remains?|appears?|may|can)\b", obj,
                   maxsplit=1, flags=re.I)[0]
    required = terms(obj)
    return bool(required and required <= terms(action))


def review_chain(question, edition, evidence, selected):
    """Follow adjacent conditional references, never jump to another procedure."""
    spans = list(evidence.values())
    decision = {s.casefold() for s in DECISION.findall(question)}
    controls = [s for s in spans if AUTHORITY.search(s["text"]) and
                decision & {d.casefold() for d in DECISION.findall(s["text"])}]
    if len(controls) != 1:
        return [], "ambiguous_dependency" if controls else "incomplete_dependency"

    def joined(a, b):
        if b["anchor"] in a["refs"] or a["anchor"] in b["refs"]:
            return True
        if a["anchor"] != b["anchor"]:
            return False
        if a.get("lists") and b.get("lists") and a["lists"][0][0] == b["lists"][0][0]:
            return True
        return depends_on(a["text"], b["text"])

    first = last = spans.index(controls[0])
    while first and joined(spans[first-1], spans[first]):
        first -= 1
    while last+1 < len(spans) and joined(spans[last], spans[last+1]):
        last += 1
    group = spans[first:last+1]
    if any(s not in group for s in selected.values()):
        return [], "incomplete_dependency"
    # A consequence word shared by two unrelated subjects is not enough.
    topic = terms(question) - terms("checks precede validation review approval eligibility "
                                    "criteria prerequisites authorization " + " ".join(decision))
    context = " ".join([edition["title"], *edition["products"],
                        *(s["heading"] + " " + s["text"] for s in group)])
    if edition["language"].startswith("zh"):
        topic = terms(re.sub(r"更换|维修|审核|检查|需要|哪些|之前|保修|条件|什么|申请|批准|进行", " ", question))
    if topic and not topic & terms(context):
        return [], "insufficient_subject_support"
    if re.search(r"\b(?:checks?|criteria|before|precede|prerequisites?)\b|检查|之前|条件", question, re.I):
        if (first == last or CONDITION.match(group[0]["text"]) or
                not any(CONDITION.search(s["text"]) for s in group)):
            return [], "incomplete_dependency"
    return group, ""


def procedure_subject(question, heading):
    """A whole procedure can be named once, above the numbered list."""
    topic = terms(re.sub("如何|怎么|步骤|请问", " ", question)) - terms("steps procedure instructions")
    return topic and topic <= terms(heading)


def heading_answer(span, focus, question):
    """Only use an inherited heading for a value, relationship or named list."""
    heading = span["heading"]
    if not heading:
        return False
    if span.get("lists"):
        return procedure_subject(question, heading)
    subject = focus - terms("value setting set")
    if not subject or not subject <= terms(heading):
        return False
    return (span["kind"] == "table" or
            re.fullmatch(r"(?:on|off|enabled|disabled|auto|manual|开启|关闭|自动|手动|"
                         r"[±+-]?\d+(?:\.\d+)?\s*[\w°%/]+)[.。]?", span["text"], re.I) or
            re.match(r"it\b|它|用于|负责|传输|发送|接收", span["text"], re.I))
