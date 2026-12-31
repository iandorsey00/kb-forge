"""Verify individual rewrites, then assemble a cited answer from authorized spans."""
import re

from .diagnostics import reject
from .safety import WARNING
from .topics import MODEL, NUMBERED

# Rewrites are intentionally constrained. Retain token order, quantities,
# polarity, proper names, versions and qualifiers. No bag-of-words entailment.
ACTION = re.compile(r"^(?:Please )?(?:install|select|choose|enter|open|connect|plug|check|verify|set|run|"
                    r"launch|press|use|enable|disable|start|pair|click|tap|confirm|switch|"
                    r"安装|打开|输入|选择|连接|检查|请)", re.I)
LOCKED = re.compile(r"\b(?:if|unless|while|when|before|after|except|never|only|without|not|"
                    r"must|should|until|may|cannot|no|requires?|required|optional)\b|如果|仅|不|未|必须", re.I)
VERBS = {"choose": "select", "verify": "check", "type": "enter", "launch": "open"}


def canonical(text):
    text = " ".join(text.split()).rstrip(".。")
    text = text.removeprefix("Please ").removeprefix("请")
    first, sep, rest = text.partition(" ")
    if ACTION.match(text) and first.lower() in (*VERBS, *VERBS.values(), "install", "open", "connect", "use"):
        first = VERBS.get(first.lower(), first.lower())
    return first + sep + rest


def supported(proposed, original):
    if not isinstance(proposed, str) or not proposed or len(proposed) > 480:
        return False
    if re.search(r"[\[\]<>\r\n]", proposed):
        return False
    if proposed == original:
        return True
    if WARNING.search(original) or LOCKED.search(original) or LOCKED.search(proposed):
        return False
    # Active descriptions of a purpose can keep the subject and the
    # infinitive without the manual's introductory wording.
    purpose = re.fullmatch(r"The purpose of (.+?) is to (.+)\.", original)
    if purpose and proposed == f"Use {purpose[1]} to {purpose[2]}.":
        return True
    if canonical(proposed) == canonical(original):
        return True
    # Preserve every character of the label, value, unit and variant.
    if original.count("|") == 1:
        label, value = map(str.strip, original.split("|"))
        return proposed in (f"{label} is {value}.", f"{label}为{value}。")
    # Remove a descriptive lead-in only for an explicit instruction.
    if original.startswith("In order to ") and ", " in original:
        goal, step = original[len("In order to "):].split(", ", 1)
        return ACTION.match(step) and proposed == f"{step[0].upper()}{step[1:]} to {goal}"
    return False


def products(row):
    names = [s for s in row.get("products", []) if isinstance(s, str) and s]
    if not names and row.get("_section_product"):
        return (row["_section_product"],)
    labels = names or NUMBERED.findall(row["title"]) or MODEL.findall(row["title"])
    return tuple(dict.fromkeys(labels))


def compose(pairs, rewrites, question, language, data, partial):
    """Only server-owned structure, never model-supplied references or status."""
    zh = language.startswith("zh")
    sources, lines = [], []
    if data is not None:
        data.update(verified_claims=0, documentary_claims=0, rendered_claims=0)
    seen = set()
    qualified = False
    def is_step(row, part):
        if row.get("_gap") and not row.get("_claims"):
            return False
        if row.get("_kind") == "procedure":
            return not WARNING.match(part) and not re.match(
                r"if |when |before |only |after |若|如果|完成|仅", part, re.I)
        return bool(ACTION.match(part))

    steps = sum(is_step(r, q) for r, q in pairs)
    number = 0
    scope = None
    previous = None
    procedures = {r.get("_bundle", r["_order"]) for r, _ in pairs if r.get("_kind") == "procedure"}
    draft_counts = {}
    for r, _ in pairs:
        if r["status"] == "draft":
            draft_counts[r["id"]] = draft_counts.get(r["id"], 0) + 1
    for row, original in pairs:
        names = products(row)
        key = (names, " ".join(original.split()).casefold())
        if key in seen and row.get("_kind") != "procedure":
            continue
        seen.add(key)
        proposed = rewrites.get((row["id"], row["url"], original))
        if data is not None:
            data["rendered_claims"] += 1
        if supported(proposed, original):
            text = proposed
            if data is not None:
                data["verified_claims"] += 1
        else:
            text = original
            if data is not None:
                data["documentary_claims"] += 1
            if proposed is not None:
                reject("unverified_rewrite")
                if data is not None and row.get("_gap") == original:
                    data["complementary_restored"] += 1
        if row not in sources:
            sources.append(row)
        if scope != names:
            number = 0
            scope = names
            if names:
                lines.append("、".join(names) if zh else " / ".join(names))
                mentioned = question.casefold()
                if row.get("_requested_codes"):
                    from .catalog import codes
                    if row["_requested_codes"] & codes(" ".join(names)):
                        mentioned += " " + names[0].casefold()
                qualified |= not any(n.casefold() in mentioned or any(
                    code.casefold() in mentioned for code in MODEL.findall(n)) for n in names)
        prefix = ""
        group = row.get("_bundle", row.get("_order", row["url"]))
        if previous != group and group in procedures and len(procedures) > 1:
            number = 0
            if row["heading"]:
                lines.append(row["heading"].split(" / ")[-1])
        if row["status"] == "draft":
            notice = row["id"] + ("（未批准的草稿）" if zh else " (unapproved draft)")
            if draft_counts[row["id"]] == 1:
                prefix = notice + " "
            elif previous != group:
                lines.append(notice)
        previous = group
        if steps > 1 and is_step(row, original):
            number += 1
            prefix = f"{number}. " + prefix
        lines.append(f"{prefix}{text} [{sources.index(row)+1}]")
    if partial and not zh and re.search(r"\bequipment\b", question, re.I) and not any(
            re.search(r"\b(?:equipment|adapter|dongle|transmitter|hardware)\b", q, re.I) for _, q in pairs):
        lines.append("The documentation does not establish whether additional equipment is required.")
    elif partial:
        lines.append("其余事项无法从文档中确认。" if zh else
                     "The documentation does not establish the remaining details.")
    if qualified:
        lines.append("您使用的是哪种型号？" if zh else "Which model are you using?")
    return "\n".join(lines), sources
