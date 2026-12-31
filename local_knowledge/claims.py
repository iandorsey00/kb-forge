"""Compare explicit documentary facts. No question, history or model text enters parsing."""
from dataclasses import dataclass
from decimal import Decimal
import re


@dataclass(frozen=True)
class Fact:
    subject: str
    property: str
    value: object
    topic: str


# Match complete statements only. A range, conditional or truncated qualifier
# must not turn into an unconditional value by matching a substring.
NUMBER = re.compile(
    r"(?P<label>[^|:：=\n]+?)\s*(?:[|:：=]|\bis\b|为|是)\s*"
    r"(?P<number>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>[%a-zA-Z°μΩ]+|伏特?|瓦特?|流明|赫兹)", re.I)
ACTIVE = re.compile(
    r"(?:(?P<subject>.+?)\s+)??(?P<neg>does not |doesn't |do not |never )?"
    r"(?P<verb>supports?|includes?|covers?|allows?)\s+(?P<feature>.+)", re.I)
COMPATIBLE = re.compile(
    r"(?:(?P<subject>.+?)\s+is\s+)?(?P<neg>not |in)?(?P<verb>compatible) with (?P<feature>.+)", re.I)
PASSIVE = re.compile(
    r"(?P<feature>.+?)\s+(?:is |are )?(?P<neg>not |never |un|in)?"
    r"(?P<verb>supported|compatible|included|covered|allowed)", re.I)
CHINESE = re.compile(r"(?P<subject>.*?)(?P<neg>不|未)?(?P<verb>支持|兼容|包含)(?P<feature>.+)")
RELATIONS = {"supported": "support", "支持": "support", "兼容": "compatible",
             "included": "include", "包含": "include", "covered": "cover", "allowed": "allow"}
UNITS = {"volt": "V", "volts": "V", "伏": "V", "伏特": "V", "流明": "lm",
         "lumen": "lm", "lumens": "lm", "瓦": "W", "瓦特": "W", "赫兹": "Hz"}
SCALE = {"mV": ("V", "0.001"), "kV": ("V", "1000"), "mW": ("W", "0.001"),
         "kW": ("W", "1000"), "kHz": ("Hz", "1000"), "MHz": ("Hz", "1000000")}


def normalize(text):
    return re.sub(r"^(?:the|a|an) ", "", " ".join(text.casefold().split()))


def context(row):
    heading = normalize(row["heading"])
    if heading in {"specs", "specifications", "technical specifications", "ratings", "requirements",
                   "prerequisites", "参数", "规格", "要求", "前提条件"}:
        return ""
    return heading


REQUIREMENT = re.compile(r"(?P<feature>.+?) (?:is|are) (?P<value>required|mandatory|optional|not required)", re.I)


def fact(quote):
    text = quote.rstrip(".。").strip()
    if "\n" in text or re.search(r"\b(if|unless|when|except|may|might|possibly)\b|如果|仅当|除非", text, re.I):
        return None
    if match := REQUIREMENT.fullmatch(text):
        feature = normalize(match["feature"])
        return Fact("", "require " + feature, match["value"].casefold() in ("required", "mandatory"), feature)
    if match := NUMBER.fullmatch(text):
        label = normalize(match["label"])
        unit = UNITS.get(match["unit"].casefold(), match["unit"])
        base, multiplier = SCALE.get(unit, (unit, "1"))
        return Fact("", label, (Decimal(match["number"]) * Decimal(multiplier), base), label + " " + unit)
    match = PASSIVE.fullmatch(text) or CHINESE.fullmatch(text) or COMPATIBLE.fullmatch(text) or ACTIVE.fullmatch(text)
    if match:
        feature = normalize(match["feature"])
        subject = normalize(match.groupdict().get("subject") or "")
        verb = match["verb"].casefold()
        relation = RELATIONS.get(verb, verb.removesuffix("s"))
        return Fact(subject, relation + " " + feature, not match["neg"], feature)
    return None
