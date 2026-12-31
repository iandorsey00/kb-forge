"""An edition-3 reading unit is a section with its controls, never a bag of sentences.

The same closure is used to narrow a noisy or oversized edition before generation
and to present the writer's choice. Span identifiers always refer to the outline
as authored, including when there are gaps in the set of displayed keys.
"""
from collections import defaultdict
import re

from . import applicability, preflight, relevance
from .references import STEP, inspect_spans
from .safety import WARNING
from .topics import HAN, UNIT_NAMES, terms


# These identify supporting material to keep. No task requires a recognized name.
CONTROL = re.compile(r"\b(?:before|preparation|prerequisites?|requirements|safety|warnings?|resolution|"
                     r"validation|verification|escalation|limitations|precautions?)\b|前提|准备|之前|前$|警告|验证|"
                     r"核对|解决|限制|注意事项|结束", re.I)
PREREQUISITE = re.compile(r"(?:before\b|only (?:after|if)\b|must\b|先|开始前|必须|禁止)"
                           r"|[^.!?。！？]*\b(?:must\b[^.!?]*\bbefore|until)\b", re.I)
PROHIBITION = re.compile(r"\b(?:do not|must not|never|only after|only if)\b|禁止|切勿|不得|仅当", re.I)
NUMBERING = re.compile(r"^\s*(?:\d{1,3}[.)、．]\s*|第.{1,3}步)")
DIAGNOSIS = re.compile(r"\b(?:fix|troubleshoot|diagnos\w*|not working|no longer|fails? to)\b|排查|无法|故障", re.I)


def numbered(span):
    return bool(span.get("lists") and span["lists"][-1][2] or NUMBERING.match(span["text"]))


def issue_at(spans, code):
    """Only the private trace contains edition-local triggers, never a second edition."""
    if code in {"product_excluded", "scope_contradiction", "exclusive_scope"}:
        return [s["key"] for s in spans if any(pattern.search(s["text"] + " " + s["heading"])
                for pattern in (applicability.EXCEPT, applicability.DENIED, applicability.ONLY))]
    if code == "document_commitment":
        return [s["key"] for s in spans if preflight.commitment(s["text"]) or preflight.commitment(s["heading"])]
    return []


class Reading:
    """Request-local outline and its dependency graph. No cross-request storage."""

    def __init__(self, spans, question, edition, audit):
        self.spans, self.issues = inspect_spans(spans)
        self.question, self.edition, self.audit = question, edition, audit
        self.focus = terms(question) - terms(" ".join(edition["products"]))
        self.groups = defaultdict(list)
        self.controls = set()
        self.links = defaultdict(set)
        self.anchors = {}
        self.children = defaultdict(set)
        self.omit = {}
        self.blocked = {}
        steps = defaultdict(set)
        for s in self.spans:
            path, text, anchor = s["path"], s["text"], s["anchor"]
            for i, a in enumerate(s["anchors"]):
                self.anchors[a] = s["anchors"][:i+1]
                self.children[a].add(anchor)
            if preflight.commitment(text) or preflight.commitment(s["heading"]):
                self.issues.append(dict(key=s["key"], reason="document_commitment", severity="blocking"))
            if (not path or CONTROL.search(path[-1]) or WARNING.search(text)
                    or not numbered(s) and PREREQUISITE.match(text)
                    or applicability.EXCEPT.search(text) and applicability.codes(text)):
                self.controls.add(anchor)
            for ref in s["refs"]:
                self.links[anchor].add(ref)
                # A branch can be selected at its last step. Keep predecessors.
                self.links[ref].add(anchor)
            if path and STEP.match(path[-1]):
                steps[tuple(s["anchors"][:-1])].add(anchor)
        for siblings in steps.values():
            first = next(iter(siblings))
            for sibling in siblings:
                self.links[first].add(sibling)
                self.links[sibling].add(first)
        for issue in self.issues:
            if issue["severity"] == "omit":
                self.omit[issue["key"]] = issue["reason"]
            if issue["severity"] == "blocking":
                self.blocked[issue["key"]] = issue["reason"]
        for s in self.spans:
            if s["key"] not in self.omit or s["key"] in self.blocked:
                self.groups[s["anchor"]].append(s)
                if s["key"] in self.blocked and (
                        re.match(r"(?:if|when|unless|until|follow|check|only)\b|若|如果|仅", s["text"], re.I)
                        or relevance.DECISION.search(question) and relevance.REVIEW.search(s["text"])):
                    self.controls.add(s["anchor"])
        self.support = self.controls - {a for a, group in self.groups.items()
                                        if any(numbered(s) for s in group)}
        audit.update(issues=self.issues, resolution=[i for i in self.issues if i["severity"] == "note"])

    def closure(self, anchor):
        """Preserve the entire branch, ancestors, constraints and transitive links."""
        required = set()
        todo = {anchor, *self.controls}
        seen = set()
        while todo:
            current = todo.pop()
            seen.add(current)
            branch = self.children[current] | set(self.anchors.get(current, [current]))
            for member in branch - required:
                todo.update(self.links[member] - seen)
            required.update(branch)
        return [s for s in self.spans if s["anchor"] in required]

    def strongest(self, candidates):
        """Only choose a unique, positively identified branch. Damage never boosts a rival."""
        scores = {}
        for anchor in candidates:
            group = self.groups[anchor]
            headings = set().union(*(terms(s["heading"]) for s in group))
            words = set().union(*(terms(s["text"]) for s in group))
            scores[anchor] = (len(self.focus & (words | headings)), len(self.focus & headings))
        best = max(scores.values(), default=(0, 0))
        if any(best):
            matches = [a for a in scores if scores[a] == best]
            if len(matches) == 1:
                return matches[0]
            # Ties within one linked procedure identify the same evidence.
            if len(matches) <= 16:
                branch = self.closure(matches[0])
                if all(self.closure(a) == branch for a in matches[1:]):
                    return matches[0]

    def choose(self, section, *, narrow=False):
        """An explicit heading wins. Auto focus is bounded to ordinary articles."""
        if section:
            matches = {a for s in self.spans for a, label in zip(s["anchors"], s["path"]) if label == section}
            if len(matches) != 1:
                return [], "ambiguous_section" if matches else "unknown_section"
            anchor, = matches
        elif not narrow:
            return self.spans, ""
        else:
            if len(self.spans) > 256:
                return [], "budget"
            anchor = self.strongest(self.groups)
            if not anchor:
                return [], "ambiguous_section"
        self.audit["focus_anchor"] = anchor
        return self.closure(anchor), ""

    def prepare(self, section, stats):
        group, error = self.choose(section)
        # A missing prerequisite must not be mistaken for an unrelated appendix.
        # Never discard the best matching group because its evidence is damaged.
        if not section:
            tables = {s["anchor"] for s in group if s["kind"] == "table"}
            if self.blocked or len(tables) > 1 or not preflight.heading_scope(self.edition, group, self.question):
                smaller, issue = self.choose("", narrow=True)
                if not issue:
                    group = smaller
        return self.admit(group, stats, error)

    def admit(self, group, stats, error=""):
        keys = {s["key"] for s in group}
        blocked = {k: v for k, v in self.blocked.items() if k in keys}
        if blocked:
            error = "illustration" if "missing_illustration" in blocked.values() else "dependency"
            if "document_commitment" in blocked.values():
                error = "authority"
        group = [s for s in group if s["key"] not in self.omit]
        if not group and not error:
            error = "missing_evidence"
        if not error and not preflight.heading_scope(self.edition, group, self.question):
            error = "scope"
        declared = applicability.codes(" ".join(self.edition["products"]) or self.edition["title"])
        for span in group:
            # A body can explicitly address a different variant even if the
            # heading doesn't. Never let the parent label override it.
            local = applicability.LOCAL.match(span["text"])
            if local and declared and applicability.requested(local[1], declared) - declared:
                blocked[span["key"]] = "incompatible_scope"
                error = "scope"
        self.audit.update(closure=[s["key"] for s in group], triggers=list(blocked),
                          dependencies=sorted(set(blocked.values())))
        stats.update(eligible_spans=len(group), blocking_issues=len(blocked),
                     nonblocking_issues=sum(i["key"] not in blocked and i["severity"] != "note" for i in self.issues),
                     resolved_references=len(self.audit["resolution"]))
        return group, error

    def answer_group(self, evidence, selected):
        """Keep dependent siblings. Don't silently splice different procedures."""
        candidates = {s["anchor"] for s in evidence.values()} - self.support
        if len(candidates) <= 1:
            return list(evidence.values())
        selected_groups = {s["anchor"] for s in selected.values()} & candidates
        anchor = self.strongest(candidates)
        if not anchor and len(selected_groups) == 1:
            anchor, = selected_groups
        if not anchor:
            return []
        branch = [s for s in self.closure(anchor) if s["key"] in evidence]
        if selected_groups and not selected_groups.intersection(s["anchor"] for s in branch):
            return []
        return branch


# Material attributes require independent support. A category noun such as
# "equipment" is not itself a specification. Preserve the entire qualified row.
MEASURES = terms("voltage frequency current port wattage accuracy pressure temperature distance "
                 "weight speed capacity dimensions duration version range 电压 频率 端口 压力 温度 容量 版本")
COMBINED = re.compile(r"\b(?:together|combination|both|pair of)\b|组合|共同|同时", re.I)
INDEPENDENT = re.compile(r"\b(?:alone|by itself|on its own|independently)\b|单独|独立", re.I)


def applicable_answer(plan, evidence, selected, focus, function, sequence):
    """Check the selected subject and preserve the smallest intact documentary unit.

    Return (group, sequence, limitation). Empty groups withhold the answer.
    A partial answer quotes the supported material under a specific limitation.
    """
    group = plan.answer_group(evidence, selected)
    if not group:
        return [], False, "ambiguous_section"
    q = plan.question
    choice = [s for s in group if s["key"] in selected]
    if not choice:
        return [], False, "unrelated"
    body = "\n".join(s["text"] for s in group)
    topic = focus - terms(" ".join(plan.edition["products"]))
    # Only count a product name as context. It cannot establish a property.
    if not topic:
        topic = focus
    linked = any(s["refs"] for s in group)
    actions = [s for s in group if numbered(s)]
    procedure = bool(actions or sequence)
    match = any(topic & terms(s["text"]) or relevance.heading_answer(s, topic, q) for s in choice)
    # A title may stand in for a missing heading, never override a
    # different task identified by a populated heading.
    title = plan.edition["title"]
    title_task = bool(actions) and all(not s["path"] for s in actions) and relevance.procedure_subject(q, title)
    if not match and actions and HAN.search(q) and len(topic & terms(title)) >= 2:
        # A coordinated phrase can share a suffix across two actions. The
        # characters can recur separately with no intact bigram in common.
        subject = set("".join(HAN.findall(q))) - set(title)
        match = len(subject.intersection("".join(s["text"] for s in actions))) >= 3
    if not match and not (procedure and (title_task or topic & terms(body)
                                         or any(topic & terms(s["heading"]) for s in choice))):
        return [], False, "unrelated"

    support = terms(body + " " + " ".join(s["heading"] for s in group))
    missing = (topic & MEASURES) - support
    for unit, aliases in UNIT_NAMES.items():
        if unit in support:
            missing = missing - aliases
    if missing:
        return [], False, "missing_property"

    if function:
        # Attribute an individual function only when the relationship is explicit.
        # Prefer an explicit multiword subject to a common head noun such as "lead".
        subject = re.search(r"\b(?:what does|purpose of|function of) (?:the )?(.+?)(?: do\b| in |\?|$)", q, re.I)
        obj = terms(subject[1]) if subject else set()
        candidates = [s for s in group if relevance.documented_function(s, topic, component=obj)]
        applicable = [s for s in candidates if s in choice]
        if not applicable and len(candidates) == 1:
            applicable = candidates
        if applicable:
            return [s for s in group if s in applicable or WARNING.search(s["text"]) or
                    PROHIBITION.search(s["text"]) or relevance.QUALIFICATION.search(s["text"])], False, ""
        if not INDEPENDENT.search(q):
            combined = [s for s in choice if any(
                COMBINED.search(part) and topic & terms(part) and obj <= terms(part)
                for part in re.split(r"[.!?。！？]", s["text"]))]
            if combined:
                return combined, False, "combined_only"
        return [], False, "missing_property"

    if actions:
        # A literal prohibition and its opposite command cannot form a safe
        # sequence. Retain conditional alternatives as written.
        for action in actions:
            command = NUMBERING.sub("", action["text"]).rstrip(".。").casefold()
            if command and any(s["text"].casefold()[stop.end():].strip().rstrip(".。") == command
                               for s in group if s != action
                               for stop in PROHIBITION.finditer(s["text"])):
                return [], False, "conflict"
        # A warning brings its controls into the closure. It cannot attach
        # a second independent operating sequence to this answer.
        paths = {s["anchor"] for s in actions if s["path"] and not CONTROL.search(s["path"][-1])}
        if len(paths) > 1 and any(not plan.links[a] for a in paths):
            return [], False, "ambiguous_section"
        first = actions[0]
        if (first.get("lists") and first["lists"][0][1] != 1 or
                not first.get("lists") and re.match(r"^(?:[2-9]|\d{2,})[.)、．]", first["text"])):
            return [], False, "dependency"
    # Don't attach independent paths in an otherwise unstructured article.
    if not procedure and not linked and not any(s["kind"] in {"table", "pdf"} for s in group):
        if not any(relevance.DEPENDENCY.search(s["text"]) or "[" in s["text"] or CONTROL.search(s["heading"])
                   for s in group) and not re.search(r"\bhow\b|如何|怎么|怎样", q, re.I):
            group = choice
    if any(after in group and plan.omit.get(before["key"]) == "requires_installed"
           for before, after in zip(plan.spans, plan.spans[1:])):
        return group, procedure, "partial_setup"
    if DIAGNOSIS.search(q) and not (linked or actions or any(CONTROL.search(s["heading"]) for s in group)):
        return group, False, "checks_only"
    return group, procedure, ""


MESSAGES = {
    "ambiguous_section": ("Select one applicable section or inspect the original.", "请选择一个适用章节或查看原文。"),
    "unknown_section": ("The requested section could not be identified. Check the original.", "无法确定所选章节，请查看原文。"),
    "unrelated": ("The selection does not address this question. Check the original.", "所选内容未回答此问题，请查看原文。"),
    "qualified": ("Documented configuration", "本文配置"),
    "missing_evidence": ("This edition does not establish the answer. Inspect the original.",
                         "本版未说明答案，请查看原文。"),
    "missing_property": ("This edition does not establish the requested property or individual function.",
                         "本版未说明所问属性或单独功能。"),
    "scope": ("The requested product or variant does not match the documented scope. Check the original.",
              "所问产品或型号与本文适用范围不符，请核对原文。"),
    "product_excluded": ("The document explicitly excludes the requested product. Do not apply this procedure.",
                         "原文明确排除所问型号，请勿套用此步骤。"),
    "authority": ("This action requires authorized human review. No approval or action has been issued.",
                  "此操作须由授权人员审核。未作批准或执行。"),
    "illustration": ("A required illustration needs checking in the original.", "请在原文核对必要的图示。"),
    "dependency": ("A necessary step, condition or reference could not be verified. Check the original.",
                   "无法核实必要步骤、条件或引用，请查看原文。"),
    "budget": ("The complete evidence exceeds the safe request budget. Select a section or inspect the original.",
               "完整证据超出安全上下文范围，请选择章节或查看原文。"),
    "partial_setup": ("Partial · Only if the documented application is already installed. Check the original for setup.",
                      "部分说明 · 仅适用于已安装文中应用的情况。安装方法请核对原文。"),
    "checks_only": ("Partial · Documented checks only. This does not establish the fault or a complete repair.",
                    "部分说明 · 仅列出文中检查项，无法确定故障原因或完整维修方法。"),
    "combined_only": ("Partial · The document explains the combination. It does not establish the individual function.",
                      "部分说明 · 文中只说明组合功能，无法确认单独作用。"),
}


def notice(label, stats, edition, question, zh, default):
    answered = label in {"procedure", "documentary", "explanation"}
    stats["coverage"] = "source" if label == "source" else "withheld"
    limitation = stats.get("limitation")
    if answered:
        explicit = any(applicability.mentions(n, question.casefold()) for n in applicability.labels(edition))
        qualified = not explicit and (edition["products"] or applicability.codes(edition["title"]))
        stats["coverage"] = "partial" if limitation else "qualified" if qualified else "full"
        if limitation:
            return MESSAGES[limitation][zh]
        if qualified:
            return default + " · " + MESSAGES["qualified"][zh]
    if stats.get("preflight") == "product_excluded":
        return MESSAGES["product_excluded"][zh]
    if limitation in MESSAGES:
        return MESSAGES[limitation][zh]
    return MESSAGES["missing_evidence"][zh] if label == "unknown" else default
