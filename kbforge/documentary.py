"""Private reading copy from the same Pandoc blocks and anchors as the workspace."""
from urllib.parse import quote, unquote

from .site_api import ArticleText


class Outline(ArticleText):
    def capture(self, blocks, intro, url):
        self.spans = []
        path = []
        serial = 0
        refs, issues = [], []

        def inline(nodes):
            parts = []
            for node in nodes:
                kind, data = node["t"], node.get("c")
                if kind == "Str":
                    parts.append(data)
                elif kind in ("Space", "SoftBreak", "LineBreak"):
                    parts.append(" " if kind == "Space" else "\n")
                elif kind == "Code":
                    parts.append(data[1])
                elif kind in ("Emph", "Strong", "Underline", "SmallCaps"):
                    parts.append(inline(data))
                elif kind in ("Span", "Quoted"):
                    parts.append(inline(data[1]))
                elif kind in ("Link", "Image"):
                    parts.append(inline(data[1]))
                    target = data[-1][0]
                    if kind == "Image":
                        issues.append("illustration")
                    elif target.startswith("#"):
                        refs.append(unquote(target[1:]))
                    else:
                        issues.append("external_reference")
                elif kind == "Note":
                    parts.append(" (" + prose(data) + ")")
                else:
                    issues.append("unsupported_inline")
            return "".join(parts)

        def prose(items):
            if any(i["t"] not in ("Plain", "Para") for i in items):
                issues.append("complex_cell")
            return "\n".join(inline(i["c"]) for i in items if i["t"] in ("Plain", "Para"))

        def emit(kind, text, **extra):
            anchor = path[-1][1] if path else intro
            names = [p[2] for p in path]
            self.spans.append(dict(kind=kind, text=text, heading=" / ".join(names), path=names,
                                   anchors=[p[1] for p in path], anchor=anchor,
                                   url=url + "#" + quote(anchor), refs=refs.copy(), issues=issues.copy(),
                                   location=len(self.spans) + 1, **extra))
            refs.clear()
            issues.clear()

        def table(data):
            _, caption, columns, head, bodies, foot = data
            if (len(head[1]) != 1 or foot[1] or caption[1] or
                    any(row_heads or mid for _, row_heads, mid, _ in bodies)):
                issues.append("complex_table")
                return emit("table", "")
            rows = []
            for _, cells in head[1] + [r for body in bodies for r in body[-1]]:
                row = [prose(c[-1]) for c in cells]
                if (len(row) != len(columns) or not all(row)
                        or any(c[2:4] != [1, 1] for c in cells)):
                    issues.append("uncertain_cells")
                rows.append(row)
            if len(set(rows[0])) != len(columns) or len(rows) < 2:
                issues.append("uncertain_columns")
            text = "\n".join(" · ".join(f"{h}: {v}" for h, v in zip(rows[0], row)) for row in rows[1:])
            emit("table", text, headers=rows[0], rows=rows[1:])

        def walk(items, trail=()):
            nonlocal serial
            for node in items:
                kind, data = node["t"], node.get("c")
                if kind == "Header":
                    level, attr, label = data
                    while path and path[-1][0] >= level:
                        path.pop()
                    path.append((level, attr[0], inline(label)))
                elif kind in ("OrderedList", "BulletList"):
                    serial += 1
                    number = serial
                    ordered = kind == "OrderedList"
                    start, rows = (data[0][0], data[1]) if ordered else (1, data)
                    for index, row in enumerate(rows, start):
                        walk(row, trail + ((number, index, ordered),))
                elif kind in ("Plain", "Para"):
                    emit("item" if trail else "paragraph", inline(data), lists=[list(t) for t in trail])
                elif kind == "CodeBlock":
                    if "mermaid" in data[0][1]:
                        issues.append("diagram")
                    emit("code", data[1])
                elif kind == "Table":
                    table(data)
                elif kind in ("BlockQuote", "Div"):
                    walk(data if kind == "BlockQuote" else data[1], trail)
                elif kind != "HorizontalRule":
                    issues.append("unsupported_block")
                    emit("unknown", "")
        walk(blocks)
