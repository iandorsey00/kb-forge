"""Bounded coverage checks on original, scope-filtered article evidence only."""
import re
from time import perf_counter

from .catalog import codes
from .diagnostics import checkpoint, elapsed, reject
from .evidence import choices
from .procedures import allowed_operation, requested
from .query import intent
from .safety import DIRECTIVE, WARNING
from .topics import terms
from .synthesis import products
from .units import ESCALATION, INTERNAL, SINGLE, TESTED, anchored

# A question category is a search constraint, never a claim. A mention of
# an accessory (for example in a port inventory) cannot satisfy it alone.
CATEGORIES = {key: re.compile(pattern, re.I) for key, pattern in {
    "hardware": r"\b(?:hardware|equipment|accessor(?:y|ies)|dongles?|adapters?|transmitters?)\b|硬件|设备|配件|发射器|适配器",
    "software": r"\b(?:software|apps?|applications?|programs?)\b|软件|应用程序",
    "prerequisite": r"\b(?:prerequisites?|beforehand|preparation|before starting)\b|前提条件|准备工作",
    "network": r"\b(?:network|subnet|vlan|hotspot|ssid)\b|网络|热点|子网",
    "path": r"\b(?:where|navigation|menu path|location)\b|在哪里|路径|位置",
    "setting": r"\bsettings?\b|设置",
    "method": r"\b(?:methods|alternatives|ways|options)\b|哪些方式|哪些方法",
}.items()}
RELATION = re.compile(r"\b(?:optional|required|requires?|needed|must|allows?|enables?|supports?|using|use|without|install|launch|before|prerequisite)\b|可选|需要|必须|支持|可用|用于|安装|使用|之前|前提", re.I)
SERVICE = re.compile(r"\b(?:diagnostic\w*|maintenance|troubleshoot\w*|repair\w*|replace\w*|servicing|charging|storage|debug)\b|维修|维护|调试|更换|充电|存储", re.I)
PATH = re.compile(r"(?:\S\s*(?:>|→|›)\s*\S)|\b(?:under|navigate to)\b|位于|依次打开", re.I)
INSTALL = re.compile(r"^(?:please )?(?:install|launch|download)\b|^(?:请)?(?:安装|启动|下载)", re.I)


def categories(question):
    if SINGLE.search(question):
        return set()
    asked = {k for k, pattern in CATEGORIES.items() if requested(pattern, question)}
    if len(asked) < 2 and not re.search(
            r"\b(?:how|and|or|also|alternatives|methods|ways|options)\b|如何|怎样|还有|和|或|哪些方式|哪些方法", question, re.I):
        return set()
    return asked


def witnesses(row, part):
    found = {k for k, pattern in CATEGORIES.items() if pattern.search(part)}
    if re.search(r"without (?:installing |using )?(?:an? )?(?:app|software)|无需安装", part, re.I):
        found.discard("software")
    if INSTALL.search(part):
        found.add("software")
    if PATH.search(part):
        found.add("path")
    else:
        found.discard("path")
    if row.get("_kind") == "procedure" or RELATION.search(part) and found & {"hardware","software"}:
        found.add("method")
    if not RELATION.search(part):
        found -= {"hardware", "software", "prerequisite"}
    return found


def scoped(row, part, plan):
    text = row["heading"] + " " + part
    if (any(p.search(text) for p in (DIRECTIVE, INTERNAL, TESTED, SERVICE, WARNING))
            or ESCALATION.match(part)
            or not allowed_operation(plan.focus, text)):
        return False
    target = codes(plan.focus)
    labels = " ".join(row["products"]) or row["title"]
    if target and (not codes(labels + " " + text) & target or codes(text) - target):
        return False
    if plan.family and plan.family not in terms(labels + " " + text):
        return False
    # Different symptoms, connection methods and advanced variants of the
    # same operation must not be merged by a shared category name.
    if plan.task:
        return intent(text) == plan.task
    return anchored(row["heading"], "", plan.focus)


def relevant_category(gap, text):
    if gap == "path":
        return PATH.search(text)
    if gap == "software" and INSTALL.search(text.lstrip("1. ")):
        return True
    if gap == "method":
        return RELATION.search(text)
    return CATEGORIES[gap].search(text)


def supplement(plan, keys, chosen, primary, editions, ordinals, remaining, prepare, data):
    """Return at most one small, independently actionable secondary unit."""
    start = perf_counter()
    asked = categories(plan.original)
    options = choices(primary, plan.focus)
    covered = set()
    for row, part in options.values():
        covered.update(witnesses(row, part) & asked)
    gaps = asked - covered
    # A plural request can be satisfied by a second, independently
    # documented method. Do not duplicate a method already described.
    primary_methods = set()
    if "method" in asked:
        primary_methods = {kind for row, part in options.values()
                           for kind in witnesses(row, part) if kind in ("hardware", "software")}
        if len(primary_methods) == 1:
            gaps.add("method")
    data.update(requested_categories=sorted(asked), primary_categories=sorted(covered),
                uncovered_categories=sorted(gaps), complementary_considered=0,
                complementary_accepted=0, complementary_restored=0)
    try:
        if not options or not gaps or len(options) >= 40 or remaining <= 0:
            return []
        # An explicit selector proposal has priority, then published
        # evidence in retrieval order. Never search outside the menu.
        candidates = sorted(keys, key=lambda k: (k not in chosen, editions[k]["status"] != "published"))
        for key in candidates:
            if key == chosen[0]:
                continue
            checkpoint()
            doc = editions[key]
            data["complementary_considered"] += 1
            if not any(relevant_category(g, s["text"]) for s in doc["sections"] for g in gaps):
                reject("complementary_no_gap")
                continue
            parts, _, cut = prepare(doc, ordinals[key], plan, min(remaining, 1600))
            for row, part in choices(parts, plan.focus).values():
                found = witnesses(row, part)
                match = gaps & found
                if not match or not scoped(row, part, plan):
                    continue
                if match == {"method"} and not ((found & {"hardware","software"}) - primary_methods):
                    continue
                if match & {"prerequisite", "setting", "path", "network"} and (
                        not products(row) or products(primary[0]) != products(row)):
                    continue
                if row.get("_bundle") or cut or len(part) > 480:
                    continue
                if not products(row) and products(primary[0]):
                    # Do not visually attach an unqualified method to a
                    # named product when no scope can be established.
                    continue
                if "hardware" in found:
                    # Require the actual hardware relationship, not an
                    # operation label above an unrelated accessories list.
                    if plan.task and intent(part) != plan.task:
                        continue
                    if not re.search(r"\b(?:allows?|enables?|supports?|requires?|needed|required|using|use|without)\b|支持|用于|需要|使用|可用", part, re.I):
                        continue
                if row.get("_claims"):
                    # A supplement must stand alone. Never restore neighboring
                    # methods or service instructions by selecting one row.
                    if (row.get("_kind") != "procedure" or len(options) + len(row["_claims"]) > 40
                            or not all(scoped(row, line, plan) for line in row["_claims"])):
                        continue
                elif row["excerpt"].strip() != part:
                    continue
                data["complementary_accepted"] = 1
                data["complementary_categories"] = sorted(match)
                return [dict(row, _gap=part, _before="prerequisite" in match)]
            reject("complementary_inapplicable")
        return []
    finally:
        data["coverage_ms"] = elapsed(start)
