"""Recognize static contents lists and remove their exact Markdown source lines."""

import json
import re

from .repository import inline_text, pandoc


CONTENTS_TITLES = {"contents", "tableofcontents", "目录", "目錄"}
PAGE_SUFFIX = re.compile(r"(?:\s+|[.．·…]{2,})\s*[0-9]+$")
SECTION_NUMBER = re.compile(r"^[0-9]+(?:\.[0-9]+)*[.、)]?\s+")
SOURCE_RANGE = re.compile(r"(\d+):(\d+)-(\d+):(\d+)")


def heading_key(text):
    return SECTION_NUMBER.sub("", " ".join(text.casefold().split()))


def contents_title(block):
    kind = block["t"]
    nodes = block["c"][2] if kind == "Header" else block.get("c") if kind == "Para" else []
    title = "".join(inline_text(nodes).casefold().split()).rstrip(":：")
    return title in CONTENTS_TITLES


def is_entry(nodes, titles):
    first, *rest = nodes
    if first["t"] == "Link" and first["c"][-1][0].startswith("#"):
        suffix = inline_text(rest).strip()
        return not rest or (all(node["t"] in ("Str", "Space") for node in rest)
                            and bool(re.fullmatch(r"[.．·…\s]*[0-9]+", suffix)))
    if not all(node["t"] in ("Str", "Space", "Emph", "Strong", "Code") for node in nodes):
        return False
    text = inline_text(nodes)
    return heading_key(text) in titles or heading_key(PAGE_SUFFIX.sub("", text)) in titles


def contents_entries(block, titles):
    kind = block["t"]
    if kind in ("OrderedList", "BulletList"):
        items = block["c"][1] if kind == "OrderedList" else block["c"]
        return bool(items) and all(item and all(contents_entries(part, titles) for part in item) for item in items)
    if kind not in ("Para", "Plain"):
        return False
    lines = [[]]
    for node in block["c"]:
        if node["t"] in ("SoftBreak", "LineBreak"):
            lines.append([])
        else:
            lines[-1].append(node)
    return all(line and is_entry(line, titles) for line in lines)


def static_contents(blocks, depth):
    if not any(block["t"] == "Header" and block["c"][0] <= depth and not contents_title(block)
               for block in blocks):
        return []
    titles = {heading_key(inline_text(block["c"][2])) for block in blocks
              if block["t"] == "Header" and not contents_title(block)}
    titles.discard("")
    ranges = []
    for index, block in enumerate(blocks):
        if not contents_title(block):
            continue
        end = index + 1
        while end < len(blocks) and not contents_title(blocks[end]) and contents_entries(blocks[end], titles):
            end += 1
        if end > index + 1:
            ranges.append((index, end))
    return ranges


def without_static_contents(blocks, ranges):
    kept = []
    start = 0
    for first, end in ranges:
        kept.extend(blocks[start:first])
        start = end
    kept.extend(blocks[start:])
    return kept


def source_range(block):
    kind = block["t"]
    if kind not in ("Header", "Div"):
        return None
    attributes = block["c"][1 if kind == "Header" else 0][2]
    if match := SOURCE_RANGE.fullmatch(dict(attributes).get("data-pos", "")):
        start, column, end, end_column = map(int, match.groups())
        if column == 1:
            return start - 1, end - (end_column == 1)
    return None


def remove_static_contents(body, depth):
    blocks = json.loads(pandoc(body, "json"))["blocks"]
    ranges = static_contents(blocks, depth)
    if not ranges:
        return body
    located = json.loads(pandoc(body, "json", source_positions=True))["blocks"]
    if len(located) != len(blocks):
        return body
    lines = body.splitlines(keepends=True)
    for first, end in reversed(ranges):
        start = source_range(located[first])
        last = source_range(located[end - 1])
        following = source_range(located[end]) if end < len(located) else None
        if not start or not last or (end < len(located) and not following):
            return body
        stop = min(last[1], following[0]) if following else last[1]
        if not start[0] < stop <= len(lines):
            return body
        if any(re.match(r" {0,3}\[[^\]]+\]:", line) for line in lines[start[0]:stop]):
            return body
        del lines[start[0]:stop]
    edited = "".join(lines)
    # Deleting a source range must preserve every other block and heading anchor.
    if json.loads(pandoc(edited, "json"))["blocks"] != without_static_contents(blocks, ranges):
        return body
    return edited
