"""Preserve procedure and table relationships in authorized passages."""
import re

from .diagnostics import reject
from .procedures import (AUDIO, CONSOLE, MEETING, NETWORK, POWER_FAILURE, SHARING,
                         TOUCH, WIRELESS, allowed_operation, fragments, OPERATIONS, requested)
from .query import SPECIAL
from .safety import DIRECTIVE, WARNING, STOP, safety_shutdown
from .topics import MODEL, terms

NUMBER = re.compile(r"(?m)^[ \t]*(?:(?:step|步骤)\s*)?(\d+)[.)、:：](?!\d)\s*", re.I)
ESCALATION = re.compile(r"^(?:if |when |after |若|如果|完成).*(?:contact|report|service|review|escalat|inspection|support|联系|报修|检查)", re.I)
TESTED = re.compile(r"\b(?:tested (?:on|with|using|configuration)|test environment|example configuration)\b|测试环境|测试配置", re.I)
INTERNAL = re.compile(r"\b(?:re-?imag\w*|reinstall (?:the )?(?:system|os)|disassembl\w*|"
                      r"open (?:the )?(?:case|chassis)|replace\w* (?:\w+ ){0,3}"
                      r"(?:board|module|battery|antenna|amplifier|hardware|power supply))\b|重装系统|拆机|更换主板", re.I)
HEADER = re.compile(r"\b(?:method|mode|model|variant|connection|product|interface|option|version|device)\b|型号|方式|产品|连接|版本", re.I)
OTHER = re.compile(r"\b(?:maintenance|accessories|package|firmware|black screen|no video|microphone|camera|rotation)\b|黑屏|麦克风|摄像头", re.I)


def table(row, question):
    """Project a rectangular table into explicitly labeled cells. Never fill down."""
    lines = [line for line in row["excerpt"].splitlines() if "|" in line]
    if not lines:
        return None
    def cells(line):
        return [s.strip() for s in line.split("|")]
    headers = cells(lines[0])
    if len(headers) < 2 or not HEADER.search(headers[0]):
        return None
    if not all(headers) or len(set(headers)) != len(headers):
        return []
    models = set(m.casefold() for m in MODEL.findall(question))
    # A named method in the question also restricts alternative rows.
    methods = [i for i, h in enumerate(headers) if re.search(r"method|方式", h, re.I)]
    names = set()
    for line in lines[1:]:
        fields = cells(line)
        if len(fields) == len(headers):
            names.update(fields[i].casefold() for i in methods if fields[i] and
                         re.search(r"(?<![a-z0-9])" + re.escape(fields[i]) + r"(?![a-z0-9])", question, re.I))
    labels = [i for i,h in enumerate(headers) if HEADER.search(h)]
    values = [i for i,h in enumerate(headers) if i not in labels]
    if not values:
        return []
    focus = terms(question)
    matching = [i for i in values if terms(headers[i]) & focus]
    if not matching and (len(values) != 1 or not any(
            terms(line) & focus - terms(row["heading"]) for line in lines[1:])):
        return []
    parts = []
    originals = []
    for line in lines[1:]:
        fields = cells(line)
        if (len(fields) != len(headers) or not all(fields) or DIRECTIVE.search(line)
                or not allowed_operation(question, line) or re.fullmatch(r"[:\s|-]+", line)):
            reject("ambiguous_table")
            continue
        identity = " ".join(fields[i] for i in labels)
        codes = {m.casefold() for m in MODEL.findall(identity)}
        if names and not any(fields[i].casefold() in names for i in methods):
            continue
        if models and codes and not models & codes:
            continue
        for v in matching or values:
            if any(fields[i] in ("—", "-", "?", "…") for i in labels+[v]):
                continue
            if not terms(headers[v] + " " + fields[v] + " " + row["heading"]) & focus:
                continue
            parts.append(" · ".join(f"{headers[i]} {fields[i]}" for i in labels) + " — " + headers[v] + ": " + fields[v])
            originals.append(line)
    return list(zip(parts, originals))


def applicable(row, task, question):
    """Classify the local subject before looking at individual operations."""
    heading, body = row["heading"], row["excerpt"]
    if CONSOLE.search(row["title"] + " " + heading) and not CONSOLE.search(question):
        return False
    if INTERNAL.search(heading) and not requested(INTERNAL, question):
        return False
    if not task or any(requested(p, question) for p in OPERATIONS):
        return True
    if TESTED.search(heading) and not TESTED.search(question):
        return False
    context = heading + " " + body
    # A guide for doing something is not proof of compatibility, required
    # versions, explicit exclusions or an entitlement.
    if re.search(r"\b(?:supports?|compatible|requires?|minimum|warranty|eligible)\b|支持|兼容|最低|保修", question, re.I):
        if not re.search(r"\b(?:support\w*|compatible|requir\w*|minimum|warranty|eligible)\b|支持|兼容|最低|保修", body, re.I):
            return False
    if task in SPECIAL:
        return bool(SPECIAL[task].search(context))
    if task in ("cast", "network"):
        if any(p.search(heading) for p in SPECIAL.values()) or MEETING.search(heading):
            return False
        if task == "cast" and NETWORK.search(heading) and not NETWORK.search(question):
            return False
    if task in ("power", "audio") and OTHER.search(heading) and not OTHER.search(question):
        return False
    return True


def anchored(heading, task, question):
    if task in SPECIAL:
        return SPECIAL[task].search(heading)
    if task == "power":
        return POWER_FAILURE.search(heading)
    if task == "cast":
        return WIRELESS.search(heading) and SHARING.search(heading)
    if task == "wired":
        return "hdmi" in heading.casefold() and TOUCH.search(heading)
    if task == "audio":
        return AUDIO.search(heading)
    # Generic operations outside this vocabulary need both the requested
    # action and component in the local heading.
    leaf = terms(heading.split(" / ")[-1])
    return not task and len(leaf & terms(question)) >= 2 and bool(re.search(r"\bhow\b|如何|怎样", question, re.I))


def sequence(row, task, question):
    """Take contiguous numbered actions from the matching task, not its neighbors."""
    text = row["excerpt"]
    steps = list(NUMBER.finditer(text))
    if not anchored(row["heading"], task, question):
        return None
    if not steps:
        # Many imported procedures lose their list markup. Keep an explicit
        # settings path and its action together within a symptom-specific leaf.
        if task in SPECIAL and allowed_operation(question, row["heading"]):
            parts = list(fragments(text))
            if parts and not DIRECTIVE.search(text) and all(
                     re.match(r"^(?:open|select|enable|disable|go to|navigate|enter|choose|click|press|join|"
                              r"launch|connect|share|start|check)\b|"
                              r"^(?:打开|选中|选择|输入|启用|连接|进入|点击)", part, re.I)
                     and not INTERNAL.search(part) and not OTHER.search(part)
                     and allowed_operation(question, part) for part in parts):
                return parts
        return None
    if steps[0][1] != "1" and not any(s[1] == "1" for s in steps):
        return []
    if sum(s[1] == "1" for s in steps) > 1 or steps[0][1] != "1":
        # A mixed page is not a single coherent list. Fall back to
        # independent relevance checks instead of assuming task membership.
        return None
    if not allowed_operation(question, row["heading"]):
        return []
    lead = text[:steps[0].start()].strip()
    result = []
    if lead.endswith((":", "：")) and not re.search(r"steps|procedure|步骤", lead, re.I):
        return []
    for part in fragments(lead):
        if WARNING.search(part) or re.match(r"before |only |if |仅|若|如果", part, re.I):
            if DIRECTIVE.search(part) or not allowed_operation(question, part):
                return []
            result.append(part)
    for index, step in enumerate(steps):
        if int(step[1]) != index+1:
            if step[1] == "1":
                break
            return []
        end = steps[index+1].start() if index+1 < len(steps) else len(text)
        content = text[step.end():end]
        if DIRECTIVE.search(content.split("\n", 1)[0]):
            return []
        pieces = list(fragments(content))
        if not pieces:
            return []
        action = pieces[0]
        if re.search(r"\b(?:browser|bookmarks?|cloud storage|file manager|media player)\b|浏览器|文件管理", action, re.I):
            if not terms(action) & terms(question) - terms(row["heading"]):
                return []
        if action.endswith(("...", "…", ",", ":", "，", "：")):
            return []
        if (OTHER.search(action) and not OTHER.search(question) or
                INTERNAL.search(action) and not requested(INTERNAL, question) or
                TESTED.search(action) or re.search(r"\[\d+\]", action)):
            return []
        if not allowed_operation(question, action):
            # A documented power drain requires isolation within that
            # procedure. Never admit service/firmware instructions here.
            if not (task == "power" and re.search(r"disconnect|unplug|拔下|断开", action, re.I)
                    and not any(p.search(action) for p in OPERATIONS[:-1])):
                return []
        if task != "extended" and MEETING.search(action) and not MEETING.search(question):
            return []
        result.append(action)
        for tail in pieces[1:]:
            if ESCALATION.match(tail) or WARNING.match(tail):
                if not allowed_operation(question, tail) or INTERNAL.search(tail) or DIRECTIVE.search(tail):
                    return []
                result.append(tail)
    return result


def evidence_unit(row, plan):
    """None defers to ordinary statement filtering. False excludes this operation."""
    q, task = plan.focus, plan.task
    if STOP.search(row["excerpt"]) or safety_shutdown(row["excerpt"]):
        return False
    if not applicable(row, task, q):
        return False
    if "|" in row["excerpt"]:
        if (task == "cast" and NETWORK.search(row["heading"]) and not NETWORK.search(q)
                or task == "network" and not SHARING.search(row["heading"] + " " + row["excerpt"])):
            return False
        pairs = table(row, q)
        if pairs is not None:
            if not pairs:
                return False
            header = next(line for line in row["excerpt"].splitlines() if "|" in line)
            raw = "\n".join(dict.fromkeys([header, *(line for _, line in pairs)]))
            return dict(row, excerpt=raw, _claims=[part for part,_ in pairs], _kind="table")
    parts = sequence(row, task, q)
    if parts is not None:
        if not parts:
            return False
        return dict(row, excerpt="\n".join(parts), _claims=parts, _ordered=True, _kind="procedure")
    return None
