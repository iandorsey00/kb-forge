"""Request-local query analysis. Expansions are retrieval features, never evidence."""
from collections import Counter
from dataclasses import dataclass
import os
import re

from .procedures import (AUDIO, DEFINITION, NETWORK, POWER_FAILURE, SHARING, TOUCH,
                         WIRELESS, followup)
from .topics import MODEL

LOSS = re.compile(r"disconnect\w*|disconnection|drops? (?:out|off|wi-?fi)|los(?:e|es|ing) (?:the )?(?:network|wi-?fi)|断开|掉线|断网", re.I)
EXTEND = re.compile(r"extend(?:ed|ing)? (?:the )?(?:desktop|display|screen|mode)|second (?:desktop|monitor)|扩展(?:屏|桌面|模式)", re.I)
WINDOW = re.compile(r"\b(?:app(?:lication)?|single|one|specific|program) window\b|窗口", re.I)
SPECIAL = {"loss": LOSS, "extended": EXTEND, "window": WINDOW}
EXPANSIONS = {
    "power": ("no power standby indicator power supply", "无法开机 电源 指示灯"),
    "cast": ("wireless presentation screen sharing software adapter", "无线投屏 应用 发射器"),
    "network": ("wireless screen sharing network requirements hotspot subnet", "无线投屏 网络要求 热点"),
    "touch": ("touch USB data function", "触控 USB 数据 用途"),
    "wired": ("HDMI input touch USB upstream cable", "HDMI 输入 触控 USB 上行"),
    "audio": ("no sound speakers audio output volume", "扬声器 没有声音 音量 输出"),
    "loss": ("Wi-Fi disconnection wireless sharing settings", "无线投屏 Wi-Fi 断开 设置"),
    "extended": ("extended desktop presentation meeting", "扩展桌面 投屏 会议"),
    "window": ("application window wireless presentation", "应用窗口 无线投屏"),
}


def typo(word):
    # Only adjacent transpositions in long, unambiguous technical vocabulary.
    for term in ("wireless", "sharing", "display", "speakers", "network", "desktop", "application", "window"):
        if len(word) == len(term) and any(word == term[:i] + term[i:i+2][::-1] + term[i+2:]
                                         for i in range(len(term)-1)):
            return term
    return word


def intent(text):
    for name, pattern in SPECIAL.items():
        if pattern.search(text) and (name != "loss" or NETWORK.search(text) or WIRELESS.search(text)):
            return name
    if POWER_FAILURE.search(text) or re.search(r"won.t start|won.t come on|dead (?:screen|display)|开不了机", text, re.I):
        return "power"
    if (WIRELESS.search(text) and SHARING.search(text)) or re.search(r"screencast|screen mirror|投屏", text, re.I):
        return "network" if NETWORK.search(text) and re.search(
            r"network|subnet|vlan|requirements?|same|hotspot|ssid|网络|子网|热点", text, re.I) else "cast"
    if TOUCH.search(text):
        if "hdmi" in text.casefold():
            return "wired"
        if DEFINITION.search(text) or re.search(r"what.+(?:for|do\?)|why|干什么", text, re.I):
            return "touch"
    if AUDIO.search(text) and re.search(r"no |silent|muted?|not |cannot hear|can't hear|声音|静音", text, re.I):
        return "audio"
    return ""


def terminology(rows):
    # Count one vote per edition, require evidence of a family prefix in
    # product labels. A repeated device noun or capitalized heading is insufficient.
    titles = {}
    prefixes = set()
    for r in rows:
        if r["id"] in titles:
            continue
        titles[r["id"]] = r["title"].casefold().split()[:1]
        for name in r["products"]:
            if len(name.split()) > 1 and MODEL.search(name):
                prefixes.add(name.split()[0].casefold())
    counts = Counter(t[0] for t in titles.values() if t)
    frequent = {p for p in prefixes if counts[p] >= max(3, len(titles)/3)}
    configured = {s.strip().casefold() for s in os.getenv("KNOWLEDGE_NEUTRAL_TERMS", "").split(",")}
    return {s for s in frequent | configured if len(s) >= 2 and s.isalpha() and
            not any(f(s) for f in (intent, NETWORK.search, TOUCH.search, WIRELESS.search, AUDIO.search))
            and s not in {"hdmi", "usb", "display", "laptop", "computer", "not", "no", "never"}}


@dataclass(frozen=True)
class Query:
    original: str
    family: str
    focus: str
    task: str
    expansion: str
    variants: tuple


def understand(rows, question, history, language):
    raw = followup(question, history)
    neutral = raw.replace("’", "'")
    family = ""
    for token in sorted(terminology(rows)):
        if re.search(r"(?<![\w-])" + re.escape(token) + r"(?![\w-])", raw, re.I):
            family = token
        # Keep qualifiers before a model code, including hyphenated codes.
        neutral = re.sub(r"(?<![\w-])" + re.escape(token) + r"(?![\w-]|\s+[a-z]*[-_]?\d)", "", neutral, flags=re.I)
    neutral = " ".join(neutral.split()) or raw
    neutral = re.sub(r"\b[a-z]{6,}\b", lambda m: typo(m[0]), neutral)
    task = intent(neutral)
    expansion = EXPANSIONS[task][language.startswith("zh")] if task else ""
    # One embedding request. Preserve the original when normalization matters.
    prefix = "\n".join(history) + "\n" if history else ""
    variants = [prefix + neutral]
    if expansion:
        variants.append(neutral + " " + expansion)
    if raw != neutral:
        variants.append(prefix + raw)
    return Query(question, family, neutral, task, expansion, tuple(dict.fromkeys(variants)))
