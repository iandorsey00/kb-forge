"""Request-local scope checks. Never use these decisions as cache membership."""
from collections import defaultdict
import re

CODE = re.compile(r"(?<![a-z0-9])([a-z]{1,18})[-_ ]?(\d{1,6})(?:[-_]?([a-z]{1,8}))?(?![a-z0-9])", re.I)
LABELS = set("""step page chapter figure table port input output hdmi usb display screen windows version
model vlan tcp udp uses produces has is at after for by within requires only to in and than about
every per each since over under from on between up down touch lot ticket case ref error code log
serial qty quantity batch times date year day month hour minute second minimum maximum rated""".split())
EXCEPT = re.compile(
    r"\b(?:except(?: for)?|exclud(?:es?|ed|ing)|not (?:for|on|applicable to|compatible with|supported on)"
    r"|does(?:n't| not) (?:apply to|cover|support)|(?:never|do not) (?:use|install|fit) (?:with|on|for|in))\b"
    r"|不适用于?|不兼容|不支持|排除|禁止用于|禁止安装在|,\s*not (?=[a-z]+-?\d)", re.I)
DENIED = re.compile(r"\b(?:is |are )?(?:excluded|unsupported|incompatible|prohibited|not (?:supported|covered|applicable))\b"
                    r"|不适用|除外", re.I)
LOCAL = re.compile(r"(?:\b(?:on|for|applies (?:only )?to|models?)\s+|适用于?\s*)(?:the )?(?:[a-z]+ )?(" + CODE.pattern + ")", re.I)
ONLY = re.compile(r"(?:\bapplies only to\b|\bonly applies to\b|仅适用于?)"
                  r"([^.!?。！？;；\n]{1,100})", re.I)
ALIAS = re.compile(r"(?:\b(?:aka|also known as|alias)\b|又名|别名)[:： ]+([\w-]+)", re.I)


def codes(text):
    return {a.lower()+b+c.lower() for a,b,c in CODE.findall(text) if a.lower() not in LABELS}


def mentions(label, text):
    return label in text and re.search(r"(?<![a-z0-9-])"+re.escape(label)+r"(?![a-z0-9-])", text)


def labels(row):
    return {s.strip().casefold() for s in row.get("products", []) if isinstance(s, str) and s.strip()}


def product_key(row):
    """A known product survives editorial title changes, keep variants distinct."""
    names = labels(row)
    if names:
        return tuple(sorted(names))
    title = row["title"].casefold()
    # Keep the family qualifier when present. A bare code can be shared.
    if match := CODE.search(title):
        if match[1] not in LABELS:
            return (title[:match.end()].strip(),)
    return (title,)


def local_label(text, target):
    """A section can explicitly name its own scope. An arbitrary mention cannot."""
    for match in LOCAL.finditer(text):
        if codes(match[1]) & target and not EXCEPT.search(text[max(0, match.start()-50):match.end()]):
            return match[1]
    return ""


def excludes(text, question, target, named):
    # Fast path for the common case without any exclusion markers.
    lower = text.casefold()
    if not any(word in lower for word in ("not", "n't", "never", "except", "exclu", "unsupported",
                                          "incompatible", "prohibited", "不", "排除", "禁止", "除外")):
        return False

    def referred(fragment):
        original = fragment.strip()
        fragment = original.casefold()
        if codes(fragment):
            return bool(codes(fragment) & target)
        # Alphabetic variants may have no code at all.
        name = re.match(r"(?:the )?([\w-]+)", fragment)
        return (any(mentions(n, fragment) for n in named) or
                name and ("-" in name[1] or original.split()[0].isupper()) and mentions(name[1], question))

    for match in EXCEPT.finditer(text):
        if referred(re.split(r"[.!?。！？\n:：;；]", text[match.end():match.end()+80].lstrip(" :："))[0]):
            return True
    for match in DENIED.finditer(text):
        left = text[max(0, match.start()-50):match.start()].strip()
        if last := re.search(r"([\w-]+)$", left):
            if referred(last[1]):
                return True
    return False


# Remove explicitly identified *incidental* codes before identifying products.
INCIDENTAL = re.compile(r"\b(?:ticket|batch|serial|reference|ref|lot|case|error|log)\s*"
                        r"(?:no\.?|number|code|id)?[:# ]+([a-z]+[-_]?\d+[a-z]*)\b", re.I)


def requested(question, known):
    question = INCIDENTAL.sub("", question)
    recognized = codes(question) & known
    compact = {c for m in CODE.finditer(question) if " " not in m[0] for c in codes(m[0])}
    if len(compact) > 1 and re.search(r"\b(?:compare|versus|vs|or|and)\b|对比|或|和", question):
        return recognized | compact
    return recognized or compact


def targets(rows, question):
    names = set()
    known = set()
    seen = set()
    question = question.casefold()
    for row in rows:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        for name in labels(row):
            if mentions(name, question):
                names.add(name)
        known.update(codes(" ".join([row["title"], *row["products"]])))
    return requested(question, known), names


def scores(rows, question, *, strict=False, rejected=None, explicit_titles=False):
    """Return eligible document IDs and strengths (metadata, local, generic, unknown).

    Use only authorized labels to resolve a family or alias. When no known
    code is present keep compact designators to detect unknown variants.
    """
    question = question.casefold()
    groups = defaultdict(list)
    for row in rows:
        groups[row["id"]].append(row)
    identities = {}
    names = {}
    families = defaultdict(set)
    qualifiers = {}
    # Optional, request-local diagnostics. Never pass these IDs to the writer.
    rejected = {} if rejected is None else rejected
    for key, group in groups.items():
        row = group[0]
        names[key] = labels(row)
        meta = codes(" ".join(names[key]))
        title = codes(row["title"])
        if meta and title and not meta & title:
            # A word followed by a separated number in prose is weak evidence
            # against explicit metadata. Still honor compact identifiers and
            # any established product label, including spaced model names.
            title_text = row["title"].casefold()
            family = {m[1] for n in names[key] for m in CODE.finditer(n)}
            if (not explicit_titles or len(title) != 1 or requested(title_text, set())
                    or any(m[1] in family for m in CODE.finditer(title_text))
                    or any(mentions(n, title_text) for g in groups.values() for n in labels(g[0]))
                    or not re.search(r"\b(?:at|in) [a-z]+ \d+\b", title_text)):
                rejected[key] = "metadata_conflict"
        identities[key] = meta or title
        for label in (names[key] or [row["title"].casefold()]):
            if m := CODE.search(label):
                family = label[:m.start()].strip()
                if family and codes(m[0]):
                    families[next(iter(codes(m[0])))].add(family)
                    qualifiers[key] = family
    known = set().union(*identities.values())
    target = requested(question, known)
    named = {n for group in names.values() for n in group if mentions(n, question)}
    for code in target:
        matched = {f for f in families[code] if mentions(f, question)}
        if matched:
            rejected.update({k: "ambiguous_family" for k in groups if code in identities[k]
                             and qualifiers.get(k) not in matched})
        elif len(families[code]) > 1:
            rejected.update({k: "ambiguous_family" for k in groups if code in identities[k]})

    result = {}
    for key, group in groups.items():
        if key in rejected:
            continue
        products = identities[key]
        if not products and not named and any(name+"-" in question or
                ("-" in name and mentions(name.split("-")[0], question)) for name in names[key]):
            rejected[key] = "variant_mismatch"
            continue
        text = "\n".join(r["heading"]+"\n"+r["excerpt"] for r in group)
        # An explicit exclusive scope can contradict otherwise positive
        # metadata. Never use the latter to make the former disappear.
        if ("only" in text.casefold() or "仅" in text) and any(
                (allowed := codes(fragment)) and
                ((products and not products & allowed) or (target and not target & allowed))
                for fragment in ONLY.findall(text)):
            rejected[key] = "exclusive_scope"
            continue
        if excludes(text, question, target, named):
            rejected[key] = "product_excluded"
            continue
        if strict and (products or names[key]) and excludes(text, "", products, names[key]):
            rejected[key] = "scope_contradiction"
            continue
        if not target and not named:
            result[key] = 0
            continue
        aliases = {a.casefold() for a in ALIAS.findall(text)}
        matched = names[key] & named or any(mentions(a, question) for a in aliases)
        if target & products or matched and (not target or target & codes(" ".join(aliases))):
            result[key] = 2
        elif target and any(local_label(r["excerpt"], target) for r in group) and not codes(" ".join(names[key])):
            result[key] = 1
        elif target and not products and any(target & codes(r["heading"]) for r in group):
            result[key] = 1
        elif target and not products and "|" in text and target & codes(text):
            result[key] = 1
        elif (target and products) or (named and names[key]):
            rejected[key] = "different_product"
            continue
        elif target or named:
            result[key] = -1
        else:
            result[key] = 0
    return result


def heading_scope(pinned, spans, question):
    """Check explicit model headings before passing a group to the writer.

    Reject mixed groups intact. The caller can recheck a narrower, explicitly
    selected section with all its dependencies. Page and list numbers aren't
    products, and a bare word followed by a count needs a known label.
    """
    headings = {s.get("heading") or " / ".join(s.get("path", [])) for s in spans}
    if not any(re.search(r"\d", h) for h in headings):
        return True
    names = labels(pinned)
    declared = codes(" ".join(names)) or codes(pinned["title"])
    target = requested(question, declared)
    found = set()
    for heading in headings:
        for part in heading.split(" / "):
            explicit = requested(part, declared | target)
            if not explicit:
                continue
            if (declared and explicit - declared) or (target and explicit - target):
                return False
            # Identical codes can belong to incompatible product families.
            if (match := re.fullmatch(r"([a-z]+)\s+([a-z]+[-_]?\d+[a-z-]*)", part.casefold())):
                families = {label.split()[0] for label in names if " " in label and codes(label) & explicit}
                if families and match[1] not in families | LABELS:
                    return False
            found.update(explicit)
    return len(found) <= 1
