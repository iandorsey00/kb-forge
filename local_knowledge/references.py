"""Edition-3 documentary links. Annotate, never mutate the shared Pandoc outline.

A defect belongs to the span that depends on it. Only the caller knows whether
that span is necessary for the requested answer.
"""
from collections import defaultdict
import re
import unicodedata


DAMAGED = re.compile(r"�|\{\{.+?\}\}|\[(?:missing|unreadable|insert |TODO)|缺页|缺失|\bTBD\b", re.I)
CAPTION = re.compile(r"(?:(?:original\s+)?(?:figure|fig\.?|image|illustration)|原?图)\s*\d+[.:。]?", re.I)
VISUAL = re.compile(r"\b(?:as shown|as illustrated|shown below|(?:see|in|using|follow|refer to) "
                    r"(?:the )?(?:figure|diagram|image|illustration))\b"
                    r"|如图|图示|见图|按图", re.I)
OPTIONAL = re.compile(r"^(?:optional\b|see [^.]+ for optional\b|further reading\b|"
                      r"for (?:more )?information\b|可选|延伸阅读)", re.I)
DOWNLOAD = re.compile(r"\bdownload\b|下载", re.I)
INSTALL = re.compile(r"install (?:the )?([\w -]{2,64}) (?:using|from) (?:the )?link (?:below|here)\.?", re.I)
PAGE = re.compile(r"(?:PDF )?Page (\d{1,6})(?: of (\d{1,6}))?", re.I)
# Match a navigation cue, then use the actual heading index to interpret its object.
CUE = re.compile(r"(?:\b(?:go to|see|refer to|proceed to|continue (?:on|to)|return to|skip to) (?:the )?"
                 r"|参见|转至|转到|跳到)(?=([^.;,?!。；，？！\n]{1,128}))", re.I)
FOLLOW = re.compile(r"\b(?:follow|per) (?:the )?([^.;,?!\n]{1,96}? (?:instructions?|procedure|checklist))\b"
                    r"|(?:按照|依照)([^。；，？！\n]{1,32}?(?:步骤|说明|流程))", re.I)
STEP = re.compile(r"(?:step\s*(\d+)\b|第\s*([\d一二三四五六七八九十]+)\s*步)", re.I)
ORDINAL = re.compile(r"^(\d{1,3})(?:[.)]\s+|[）、．]\s*)")
DESTINATION = re.compile(r"\b(?:section|step|appendix|chapter|page|resolution|validation|checklist|safety|"
                         r"instructions?|procedure|prerequisites?)\b"
                         r"|步骤|第.+[节章页]|解决方案|验证", re.I)


def normalized(label):
    """Treat encoded spaces, underscores and hyphens alike, without dropping model suffixes."""
    return re.sub(r"[\s_–—-]+", "-", unicodedata.normalize("NFKC", label.strip()).casefold())


def ordinal_gaps(spans):
    """Check visible numbers in sibling step headings, prose and rendered lists.

    Restarting at one is legitimate. A caption between two numbered actions
    may split a list in Pandoc but cannot account for a missing action.
    """
    seen, previous = set(), {}
    for s in spans:
        entries = []
        for parent, anchor, name in zip([None, *s["anchors"]], s["anchors"], s["path"]):
            if anchor not in seen and (step := STEP.match(name)):
                seen.add(anchor)
                number = step[1] or step[2]
                if number.isdecimal() and len(number) <= 6:
                    entries.append((("heading", parent), int(number)))
                elif len(number) == 1 and number in "一二三四五六七八九十":
                    entries.append((("heading", parent), "一二三四五六七八九十".index(number)+1))
        trail = s.get("lists")
        if trail and trail[-1][2]:
            serial, number, _ = trail[-1]
            if (serial, number) not in seen:  # multiple paragraphs in the same item
                seen.add((serial, number))
                entries.append(((s["anchor"], *map(tuple, trail[:-1])), number))
        elif s["kind"] == "paragraph" and (ordinal := ORDINAL.match(s["text"])):
            entries.append(((s["anchor"],), int(ordinal[1])))
        for group, number in entries:
            if number != 1 and number != previous.get(group, 0)+1:
                yield dict(key=s["key"], reason="missing_step", severity="blocking")
            previous[group] = number


def resource(span, following):
    """Keep standalone decoration out of the packet. Never drop an uncertain action."""
    text = span["text"].strip()
    kinds = span["issues"]
    if not text or CAPTION.fullmatch(text):
        if span.get("lists") or span["kind"] == "pdf" or span["refs"]:
            return "missing_step", "blocking"
        return ("decorative_figure" if text or "illustration" in kinds else "empty"), "omit"
    reference = span["refs"] or "external_reference" in kinds or "illustration" in kinds
    download = DOWNLOAD.search(text) and (reference or re.search(r"\b(?:link|below|here)\b|链接|下方", text, re.I))
    # A standalone installation pointer can be omitted *only* when the
    # following action explicitly opens that application. The caller must
    # mark this path as conditional on the installation being complete.
    if re.search(r"\blink (?:below|here)\b|下方链接", text, re.I):
        if (following and not span.get("lists") and (app := INSTALL.fullmatch(text))
                and re.fullmatch(r"(?:open|launch) (?:the )?" + re.escape(app[1]) + r"\.?",
                                 following["text"], re.I)):
            return "requires_installed", "omit"
        if not reference and not download:
            return "external_reference", "blocking"
    if reference or download:
        if not span.get("lists") and OPTIONAL.match(text) and not re.search(
                r"\b(?:must|required|warning|never|only|unless|if|before)\b|必须|禁止|警告|仅|若|[.;。；]\s*\S", text, re.I):
            return ("optional_download" if download else "optional_reference"), "omit"
        if "external_reference" in kinds or (download and not span["refs"]):
            return "external_reference", "blocking"
    if "illustration" in kinds or VISUAL.search(text):
        return "missing_illustration", "blocking"


class Headings:
    """Index populated headings, including ancestors with no body of their own."""
    def __init__(self, spans):
        self.path = {}
        self.labels = defaultdict(set)
        self.steps = defaultdict(set)
        self.ordered = set()
        for span in spans:
            anchors = span["anchors"]
            for i, (anchor, name) in enumerate(zip(anchors, span["path"])):
                if anchor in self.path:
                    continue
                self.path[anchor] = anchors[:i+1]
                self.labels[normalized(anchor)].add(anchor)
                if name.strip():
                    self.labels[normalized(name)].add(anchor)
                if step := STEP.match(name):
                    self.steps[step[1] or step[2]].add(anchor)
            if span["kind"] == "pdf":
                self.labels["page-" + str(span["page"])].add(span["anchor"])
            if span.get("lists"):
                serial, number, ordered = span["lists"][-1]
                if ordered:
                    self.ordered.add((serial, str(number)))
        self.next = dict(zip([None, *self.path], self.path))

    def text_target(self, span, label, *, mandatory=False):
        """Return candidates, or None for prose such as 'go to Settings > Display'."""
        if re.fullmatch(r"(?:following|next) section|下一节", label, re.I):
            anchor = self.next.get(span["anchor"] if span["anchors"] else None)
            return {anchor} if anchor else set()
        if step := STEP.match(label):
            number = step[1] or step[2]
            matches = self.steps[number]
            if (not matches and span.get("lists") and not any(STEP.match(name) for name in span["path"])
                    and (span["lists"][-1][0], number) in self.ordered):
                return {span["anchor"]}
        else:
            name = re.sub(r"^(?:section|chapter)\s+", "", label.strip(" '\"‘’“”《》"), flags=re.I)
            matches = self.labels.get(normalized(name), set())
            if not matches:
                # "Follow the grounding instructions" can point to "Grounding".
                stem = re.sub(r"(?: instructions?| procedure| checklist|步骤|说明|流程)$", "", name, flags=re.I)
                matches = self.labels.get(normalized(stem), set())
            if not matches and not mandatory and not DESTINATION.search(label) and label[:1] not in ('"', '“', '《'):
                return None
        # Scope a repeated heading to the nearest shared ancestor. An unrelated
        # sibling branch cannot supply a missing step, even for a unique label.
        for depth, parent in reversed(list(enumerate(span["anchors"]))):
            local = {m for m in matches if parent in self.path[m] and
                     (depth == len(span["anchors"])-1 or len(self.path[m]) <= depth+2)}
            if local:
                return local
        return {m for m in matches if len(self.path[m]) == 1} if span["anchors"] else matches


def inspect_spans(spans):
    """Return a private reading copy and per-key diagnostics. No URLs are followed."""
    output, issues, omitted = [], [], set()
    pdf, marker = 0, None
    last_label = None
    for i, span in enumerate(spans):
        output.append(dict(span, refs=[]))
        key, text = span["key"], span["text"]
        start = len(issues)
        for reason in sorted(set(span["issues"]) - {"illustration", "external_reference"}):
            issues.append(dict(key=key, reason=reason, severity="blocking"))
        if DAMAGED.search(text):
            issues.append(dict(key=key, reason="damaged", severity="blocking"))
        if span["kind"] == "pdf":
            if "|" in text or re.search(r"\S {3,}\S", text):
                issues.append(dict(key=key, reason="layout", severity="blocking"))
            if span["page"] != pdf+1:
                issues.append(dict(key=key, reason="page_gap", severity="blocking"))
            pdf = span["page"]
        elif label := PAGE.fullmatch(text.strip()):
            if marker is not None and int(label[1]) != marker+1:
                issues.append(dict(key=key, reason="page_gap", severity="blocking"))
            marker = int(label[1])
            last_label = (key, label[2])
        if issue := resource(span, spans[i+1] if i+1 < len(spans) else None):
            reason, severity = issue
            if severity == "omit":
                if len(issues) > start:
                    continue  # e.g. a malformed table with no extractable text
                omitted.add(key)
            issues.append(dict(key=key, reason=reason, severity=severity))

    if last_label and last_label[1] and marker != int(last_label[1]):
        issues.append(dict(key=last_label[0], reason="page_gap", severity="blocking"))
    populated = [s for s in spans if s["key"] not in omitted]
    issues.extend(ordinal_gaps(populated))
    index = Headings(populated)
    for original, span in zip(spans, output):
        key = span["key"]
        if original["refs"]:
            span["source_refs"] = original["refs"].copy()
        if key in omitted:
            continue

        def resolve(matches):
            if len(matches) != 1:
                reason = "ambiguous_reference" if matches else "missing_reference"
                issues.append(dict(key=key, reason=reason, severity="blocking"))
                return
            target, = matches
            if target not in span["refs"]:
                issues.append(dict(key=key, reason="resolved_reference", severity="note", target=target))
                if target != span["anchor"]:
                    span["refs"].append(target)

        for ref in original["refs"]:
            resolve({ref} if ref in index.path else index.labels.get(normalized(ref), set()))
        for cue in CUE.finditer(span["text"]):
            matches = index.text_target(original, cue[1].strip())
            if matches is not None:
                resolve(matches.intersection(span["refs"]) or matches)
        for cue in FOLLOW.finditer(span["text"]):
            matches = index.text_target(original, cue[1] or cue[2], mandatory=True)
            resolve(matches.intersection(span["refs"]) or matches)
    return output, issues
