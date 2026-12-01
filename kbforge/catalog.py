"""Grouping shared by the workspace and published documentation."""

PUBLIC_GROUPS = {
    "categories": ("Category", "类别"),
    "products": ("Product", "产品"),
    "type": ("Article type", "文章类型"),
    "language": ("Language", "语言"),
    "tags": ("Tag", "标签"),
    "regions": ("Region", "地区"),
    "countries": ("Country", "国家"),
}


def group_values(metadata, field):
    value = metadata.get(field)
    values = value if isinstance(value, list) else [value]
    labels = {}
    for entry in values:
        if isinstance(entry, str) and (label := entry.strip()):
            labels.setdefault(label.casefold(), label)
    return tuple(labels.values())


def public_groups(metadata):
    return {field: group_values(metadata, field) for field in PUBLIC_GROUPS}
