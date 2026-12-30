"""Lexical features for ranking and condition matching."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import re

# Ignore question scaffolding and generic verbs, never infer polarity from these.
COMMON = set("""
a an and are as at about after before can could did do does for from has have i if in
is it its my of on or should that the their these this to what which when where whether
will with would you your how why me tell please confirm use using guide documentation
say support supported supports required need give describe still checking check
compatible compatibility capabilities information manual model device product
then next now also again already continue persists persistent continues
not no be there any more some such must may was were been being during
troubleshoot troubleshooting documented purpose safely enable
""".split())
HAN = re.compile(r"[\u3400-\u9fff]+")


@contextmanager
def query_terms():
    """Memoize repeated headings and boilerplate for this snapshot only."""
    token = _lookup.set(lru_cache(maxsize=4096)(_terms))
    try:
        yield
    finally:
        _lookup.reset(token)


def terms(text):
    return _lookup.get()(text)


def _terms(text):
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
    for word in tuple(words):
        if word.endswith("ly") and len(word) > 5:
            words.add(word[:-2])
        if word.endswith("ing") and len(word) >= 6:
            words.add(word[:-3] + "e")
    return frozenset(words)


_lookup = ContextVar("lookup", default=_terms)
UNIT_NAMES = {
    "v": {"volt", "volts", "voltage", "伏", "伏特"}, "lm": {"lumen", "lumens", "流明"},
    "w": {"watt", "watts", "wattage"}, "hz": {"hertz", "frequency"},
    "mm": {"millimeter", "millimeters"}, "kg": {"kilogram", "kilograms"},
}


def focus_for(row, current):
    # Discard title-only matches, retaining units requested independently.
    identity = terms(row["title"])
    focus = set(current - identity - terms(row["id"]))
    for unit, names in UNIT_NAMES.items():
        if (current - identity) & names:
            focus.add(unit)
    if row["status"] in current:
        focus.add(row["status"])
    return focus or current


# Match explicit model designators, without interpreting a measurement as a
# model. A plain name can also be supplied by authorized product metadata.
MODEL = re.compile(r"(?<!\w)[a-z]+[-_]?\d+[a-z]*\b", re.I)
NUMBERED = re.compile(r"\b([A-Z][a-zA-Z]+ \d+)\b")


def scoped(rows, question, history, family=""):
    """Return eligible row indices. Never change cache membership for a query."""
    identities = {}
    for row in rows:
        if row["id"] in identities:
            continue
        title = row["title"]
        labels = {s.casefold() for s in row.get("products", []) if isinstance(s, str) and s}
        labels.update(m.casefold() for m in MODEL.findall(" ".join([title, *labels])) + NUMBERED.findall(title))
        identities[row["id"]] = labels

    def requested(text):
        text = text.casefold()
        return {label for labels in identities.values() for label in labels
                if label in text and re.search(r"(?<![a-z0-9])" + re.escape(label) + r"(?![a-z0-9])", text)}

    target = requested(question)
    # A shared family alias must not override a more specific model.
    explicit = {m.casefold() for m in MODEL.findall(question)}
    families = {re.split(r"\d", code)[0] for labels in identities.values() for code in labels
                if MODEL.fullmatch(code)}
    models = {code for code in explicit if re.split(r"\d", code)[0] in families}
    if models:
        target = models
    if not target and history and re.search(r"\b(it|its|that|still|about)\b|它|仍", question, re.I):
        target = requested(history[-1])
    def applies(row):
        if family and row["products"] and any(MODEL.search(n) for n in row["products"]):
            if not any(family in n.casefold().split() for n in row["products"]) and family not in row["title"].casefold().split():
                return False
        labels = identities[row["id"]]
        if not target or not labels or labels & target:
            return True
        # A family-wide comparison table can carry a more precise scope
        # than its article title. Never override an explicit conflicting code.
        if "|" in row["excerpt"] and not any(MODEL.search(s) for s in labels):
            return any(m.casefold() in target for m in MODEL.findall(row["excerpt"]))
        return False
    return [i for i, row in enumerate(rows) if applies(row)]
