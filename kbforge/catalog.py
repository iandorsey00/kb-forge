"""Grouping shared by the workspace and published documentation."""

from unicodedata import normalize

PUBLIC_GROUPS = {
    "categories": ("Category", "类别"),
    "products": ("Product", "产品"),
    "type": ("Article type", "文章类型"),
    "language": ("Language", "语言"),
    "tags": ("Tag", "标签"),
    "regions": ("Region", "地区"),
    "countries": ("Country", "国家"),
}


WORKSPACE_GROUPS = {"owner": "Owner", "status": "Status", "review_on": "Review date"}
DEFAULT_GROUP = "categories"


def clean_category(label):
    return " ".join(normalize("NFKC", label).split())


def catalog_settings(config):
    settings = config.get("catalog", {})
    if not isinstance(settings, dict) or settings.keys() - {"default_group", "category_aliases"}:
        raise ValueError("catalog must be an object with default_group or category_aliases.")
    default_group = settings.get("default_group", DEFAULT_GROUP)
    supported = (*PUBLIC_GROUPS, *WORKSPACE_GROUPS, "none")
    if not isinstance(default_group, str) or default_group not in supported:
        raise ValueError(f"catalog.default_group must be one of {', '.join(supported)}.")
    definitions = settings.get("category_aliases", {})
    if not isinstance(definitions, dict):
        raise ValueError("catalog.category_aliases must map category names to arrays of aliases.")
    aliases = {}
    for canonical_name, variants in definitions.items():
        if not isinstance(variants, list):
            raise ValueError(f"Category {canonical_name!r} must have an array of aliases.")
        canonical = canonical_name.strip()
        for name in [canonical_name, *variants]:
            cleaned = clean_category(name) if isinstance(name, str) else ""
            if not cleaned or "," in cleaned or "\r" in name or "\n" in name:
                raise ValueError(
                    "Category names and aliases must be nonempty single-line strings without commas."
                )
            key = cleaned.casefold()
            if aliases.setdefault(key, canonical) != canonical:
                raise ValueError(f"Category name or alias {name!r} belongs to more than one category.")
    return default_group, aliases


def group_values(metadata, field, category_aliases=None):
    value = metadata.get(field)
    values = value if isinstance(value, list) else [value]
    labels = {}
    for entry in values:
        if not isinstance(entry, str):
            continue
        label = clean_category(entry) if field == "categories" else entry.strip()
        if not label:
            continue
        if field == "categories" and category_aliases:
            label = category_aliases.get(label.casefold(), label)
        labels.setdefault(label.casefold(), label)
    return tuple(labels.values())


def category_search_text(categories, aliases):
    labels = set(categories)
    words = list(categories)
    words.extend(alias for alias, canonical in aliases.items() if canonical in labels)
    return " ".join(words)


def public_groups(metadata, category_aliases):
    return {field: group_values(metadata, field, category_aliases) for field in PUBLIC_GROUPS}
