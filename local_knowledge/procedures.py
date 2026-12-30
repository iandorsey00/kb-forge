"""Bound selectable evidence to the requested operation, before model selection."""
import re

from .diagnostics import reject
from .safety import DIRECTIVE, STOP, WARNING, safety_shutdown
from .topics import terms


# Disruptive instructions require the corresponding explicit intent. A shared
# object (e.g. "network") or an ancestor heading never authorizes the action.
OPERATIONS = tuple(re.compile(pattern, re.I) for pattern in (
    r"\b(?:factory|service|engineer(?:ing)?)\s+(?:mode|menu|settings|code)\b|工厂菜单|工程模式",
    r"\b(?:factory[- ]reset|reset(?:ting)? (?:\w+ ){0,3}(?:defaults|settings|device|unit|system)|"
    r"restore (?:\w+ ){0,2}factory|factory defaults|erase|wipe|format (?:the )?(?:disk|drive))\b|恢复出厂|清除数据",
    r"\b(?:administrat(?:or|ive)|admin|root access|privileged)\b|管理员",
    r"\b(?:firmware|bios|flash the|system update)\b|固件|系统更新",
    r"\b(?:auto(?:matic)?[- ]power[- ]on|wake[- ]on[- ]lan|schedule(?:d)? power)\b|自动开机",
    r"\b(?:shut(?:\s+\w+){0,3}\s*down|power(?:ed)?[- ]off|turn(?:ed)? (?:\w+ ){0,3}off|"
    r"power cycle|unplug|reboot|disconnect (?:the )?(?:mains|power)|cut (?:the )?power)\b|关机|断电",
))
CAPTION = re.compile(r"^(?:page \d+(?: of \d+)?|(?:auto[- ]?generated )?(?:image description|"
                     r"screenshot|alt text|figure \d+|image may contain|picture of)\b|第\d+页|截图|图片描述)", re.I)
STEP = re.compile(r"^(?:(?:step|步骤)\s*)?\d+(?:\.\d+)*[.)、:：](?!\d)\s*", re.I)
BOUNDARY = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])|\n+")
WIRELESS = re.compile(r"\b(?:wireless(?:ly)?|wi-?fi|cast(?:ing)?|mirroring)\b|无线|投屏", re.I)
SHARING = re.compile(r"\b(?:shar(?:e|es|ing)|cast(?:ing)?|mirror(?:ing)?|present(?:ation|ing)?)\b|共享|投屏|镜像", re.I)
NETWORK = re.compile(r"\b(?:network\w*|subnet|ssid|vlan|multicast|firewall|wi-?fi|lan|isolation)\b|网络|子网|局域网", re.I)
MEETING = re.compile(r"\b(?:meetings?|conference|conferencing|video calls?)\b|会议", re.I)
TOUCH = re.compile(r"\btouch\b|触控|触摸", re.I)
USB_C = re.compile(r"\b(?:usb[- ]?(?:type[- ]?)?c|type[- ]c)\b", re.I)
CONSOLE = re.compile(r"\b(?:touch console|conferencing appliance|room controller|control console)\b|触控台|会议终端", re.I)
DEFINITION = re.compile(r"\b(?:purpose|function|what (?:is|does)|used for|explain)\b|用途|作用", re.I)
AUDIO = re.compile(r"\b(?:audio|sound|speaker\w*|mute\w*|volume)\b|声音|音量|扬声器|静音", re.I)
POWER_FAILURE = re.compile(r"\b(?:no power|(?:not|won't|doesn't|cannot|can't) (?:power|turn|switch|start|boot)|"
                           r"power failure|fails? to (?:start|power|turn|boot))\b|无法开机|不开机", re.I)
TASK = re.compile(r"\b(?:install|pair|pairing|adapter|app|software|pin|passcode|"
                  r"receiver|transmitter|mirror|cast|share|sharing|present|dongle|project)\b|安装|配对|投屏", re.I)
CONDITION = re.compile(r"^(?:if |unless |only |before |when |如果|仅当|若|除非)", re.I)


def requested(pattern, question):
    match = pattern.search(question)
    return bool(match and not re.search(r"\b(?:without|avoid|except|not|never)\b[^.,?]{0,32}$|不要|避免",
                                        question[:match.start()], re.I))


def allowed_operation(question, text):
    return all(not pattern.search(text) or requested(pattern, question) for pattern in OPERATIONS)


def technical_context(question):
    return bool(WIRELESS.search(question) and SHARING.search(question) or
                TOUCH.search(question) or POWER_FAILURE.search(question) or AUDIO.search(question))


def relevant(question, row, text):
    """Require the functional relationship in the local evidence, not elsewhere on the page."""
    heading = row["heading"]
    local = heading + " " + text
    context = row["title"] + " " + local
    if not allowed_operation(question, local):
        return False
    if any(requested(op, question) for op in OPERATIONS):
        return any(op.search(question) and op.search(local) for op in OPERATIONS)
    if CONSOLE.search(context) and not CONSOLE.search(question):
        return False
    if MEETING.search(local) and not MEETING.search(question):
        return False
    if POWER_FAILURE.search(question):
        return bool(POWER_FAILURE.search(local) and
                    re.search(r"power|cord|plug|outlet|indicator|supply|breaker|socket|电源|插座", text, re.I))
    if WIRELESS.search(question) and SHARING.search(question):
        if not (WIRELESS.search(local) and SHARING.search(local)):
            return False
        if NETWORK.search(question) and not re.search(r"how (?:do|can) i", question, re.I):
            return bool(NETWORK.search(text) and (SHARING.search(text) or
                        re.search(r"\b(?:subnet|isolation|ssid|multicast|vlan|firewall|same|must)\b|同一|必须", text, re.I))
                        or NETWORK.search(heading) and
                        re.search(r"\b(?:must|require\w*|port|enabled|disabled|allow|same)\b|必须|允许", text, re.I))
        return bool(TASK.search(text) and not (NETWORK.search(text) and not
                                              re.search(r"install|app|software|pair|adapter|安装|应用", text, re.I)))
    if TOUCH.search(question):
        if USB_C.search(local) and not USB_C.search(question) and not TOUCH.search(text):
            return False
        if "hdmi" in question.casefold():
            if re.search(r"hdmi (?:out|output)\b", local, re.I) and "output" not in question.casefold():
                return False
            return bool(("hdmi" in local.casefold() and TOUCH.search(local) and
                         re.search(r"hdmi|usb|upstream|touch|触控|触摸", text, re.I)) or
                        re.search(r"hdmi input|hdmi 输入", text, re.I) or
                        (TOUCH.search(local) and re.search(r"upstream|上行", text, re.I)))
        if DEFINITION.search(question):
            return (TOUCH.search(local) and re.search(r"usb|data|cable|数据|线", local, re.I)
                    and not re.match(r"^(?:check|replace|unplug|restart|try|inspect|connect|plug|install)\b", text, re.I)
                    and re.search(r"touch|coordinates|control|data|触控|数据", text, re.I))
    if AUDIO.search(question) and re.search(r"no |silent|mute|sound|audio|声音|静音", question, re.I):
        return bool(AUDIO.search(text) or AUDIO.search(heading) and re.search(r"output device|输出设备", text, re.I))
    return True


def fragments(text):
    """Preserve conditions across wrapped lines. Keep table rows and decimal numbers intact."""
    # A number on its own is not a sentence boundary or a search result.
    text = re.sub(r"(?m)^\s*(?:\d+[.)、]?\s*)$", "", text)
    text = re.sub(r"(?<=[a-z])-\n[ \t]*(?=[a-z])", "", text)
    text = re.sub(r"(?m)(?<![.!?。！？:：|])\n[ \t]*(?=[a-z])", " ", text)
    text = re.sub(r"(?<=[,，])\n[ \t]*", " ", text)
    # Remove list markers before sentence segmentation, never decimal points.
    text = re.sub(r"(?m)^[ \t]*(?:\d+\.)+\s+(?=\D)", "", text)
    lead = ""
    for raw in BOUNDARY.split(text):
        part = STEP.sub("", raw.strip())
        if not part or CAPTION.match(part) or DIRECTIVE.search(part):
            continue
        if CONDITION.match(part) and part.endswith((":", "：", ",", "，")):
            lead = part
            continue
        yield f"{lead} {part}" if lead else part
        lead = ""


def followup(question, history):
    # Resolve a specified subject, never concatenate unrelated earlier tasks.
    if history and re.search(r"^(?:and |what about|how about|what are (?:its|the)|那|还有)", question, re.I):
        previous = history[-1]
        if NETWORK.search(question) and WIRELESS.search(previous) and SHARING.search(previous):
            return question + (" 无线投屏" if "网络" in question else " for wireless screen sharing")
    return question


def narrow(row, question):
    """Build a source-derived view. Never pass an unfiltered parent back to rendering."""
    text = row["excerpt"]
    # Emergency stops are handled independently before selection. Quarantine
    # mixed safety passages unless an explicit new task boundary separates them.
    if STOP.search(text) or safety_shutdown(text):
        return None
    if DIRECTIVE.search(row["heading"] + " " + row["title"]):
        return None
    pieces = []
    for part in fragments(text):
        if WARNING.match(part) and not allowed_operation(question, part):
            if technical_context(question) and not terms(question) & terms(part):
                reject("unrelated_warning")
                continue
            if not terms(question) & terms(row["heading"] + " " + part):
                return None
            # A local warning is a prerequisite only within the same task.
            if any(p.search(part) for p in OPERATIONS[:-1]):
                return None
        elif not relevant(question, row, part):
            reject("other_operation")
            continue
        if DIRECTIVE.search(part) or re.search(r"\[\d+\]", part):
            continue
        pieces.append(part)
    if not pieces:
        return None
    if len(pieces) == 1 and pieces[0] == text:
        return row
    return dict(row, excerpt="\n".join(pieces),
                _ordered=bool(re.search(r"(?m)^\s*1[.)、]\s", text)))
