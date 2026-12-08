"""Generate a portable authoring specification from active collection rules."""

import json

from .importing import NEXT
from .repository import LIST_FIELDS

SPEC_VERSION = 1


def authoring_spec(repo, locale="en-US"):
    def label(english, chinese):
        return chinese if locale == "zh-CN" else english

    languages = repo.config["languages"]
    ids = repo.config["identifiers"]
    language = languages[0]
    kind, template = next(iter(repo.templates.items()), ("", {"sections": []}))
    chinese_example = language.startswith("zh")
    example = {
        "id": NEXT, "language": language, "type": kind,
        "title": "检查示例工作台的指示灯" if chinese_example else "Check the sample bench indicator",
        "owner": "文档维护团队" if chinese_example else "Documentation team",
        "review_on": "2099-12-31",
    }
    samples = {"boolean": False, "integer": 1, "string": "示例" if chinese_example else "Example"}
    for field, definition in repo.custom_fields.items():
        example[field] = samples[definition["type"]]
    text = [
        label(f"# KB Forge authoring specification v{SPEC_VERSION}", f"# KB Forge 编写规范 v{SPEC_VERSION}"),
        "",
        label("## Metadata and editions", "## 元数据与语言版本"),
        "",
        label("Use UTF-8 Markdown and enclose a JSON object between two --- delimiter lines.",
              "使用 UTF-8 Markdown，并将 JSON 对象放在两行 --- 分隔符之间。"),
        label("Imports also accept standard YAML with the optional parser. Use ordinary strings, arrays, numbers and booleans.",
              "安装可选解析器后，也可导入标准 YAML。请使用普通字符串、数组、数字和布尔值。"),
        label("Set title, owner, language and a configured type. Use a YYYY-MM-DD review_on date.",
              "请填写 title、owner、language 和已配置的 type。review_on 使用 YYYY-MM-DD 日期格式。"),
        label("Optional text fields include description, author and release_note. An article-specific cover requires a destination branding file.",
              "可选文本字段包括 description、author 和 release_note。文章专用封面须存在于目标知识库的品牌资源目录。"),
        label("Optional string arrays include ", "可选字符串数组包括 ") + ", ".join(LIST_FIELDS) + ". "
        + label("related lists existing article IDs.", "related 用于列出已有文章的编号。"),
        label("New imports start as Draft, Revision 1. KB Forge sets id, status, revision and updated_on.",
              "新导入的文章从草稿修订版 1 开始。KB Forge 会设置 id、status、revision 和 updated_on。"),
        "",
        label("Article languages · ", "文章语言 · ") + ", ".join(languages),
        label("Use one source edition per article. Set translation_of to the source language and source_revision to the revision translated.",
              "每篇文章只设一个源语言版本。译文的 translation_of 为源语言，source_revision 为翻译时依据的源版本修订号。"),
        "",
        label("## Configured templates", "## 已配置的文档模板"),
        "",
    ]
    for key, definition in repo.templates.items():
        headings = ", ".join(definition["sections"]) or label("No required headings", "无必填标题")
        text.append(f"- {key} · {headings}")
    text.extend(["", label("Use level-two headings for required sections.", "必填章节使用二级标题。"),
                 "", label("## Custom metadata", "## 自定义元数据"), ""])
    text.extend(f"- {name} · {definition['type']}" for name, definition in repo.custom_fields.items())
    if not repo.custom_fields:
        text.append(label("No custom fields are configured.", "未配置自定义字段。"))
    text.extend(["", label("## Categories", "## 类别"), "",
                 label("Use configured canonical category names where available.", "如有配置，请使用类别的标准名称。")])
    for category, aliases in repo.config.get("catalog", {}).get("category_aliases", {}).items():
        text.append(f"- {category} · {', '.join(aliases) or label('No aliases', '无别名')}")
    text.extend([
        "", label("## Identifiers and packages", "## 文章编号与文章包"), "",
        label(f"New IDs use prefix {ids['prefix']}, separator {ids['separator']}, and {ids['digits']} digits starting at {ids['start']}.",
              f"新编号使用前缀 {ids['prefix']}、分隔符 {ids['separator']} 和 {ids['digits']} 位数字，从 {ids['start']} 开始。"),
        label(f"Use {NEXT} as the complete next ID placeholder. Standalone Markdown can omit id for a new article.",
              f"{NEXT} 表示下一个完整编号。独立 Markdown 文件可省略新文章的 id。"),
        label("Send one Markdown file, an article directory with <language>.md editions and assets/, or a ZIP. KB Forge exports use markdown/<ID>/.",
              "可提供一个 Markdown 文件、包含 <language>.md 和 assets/ 的文章目录，或 ZIP。KB Forge 导出包使用 markdown/<ID>/。"),
        label("Use a relative image reference such as ![Sample indicator](assets/indicator.png){width=60%}. Link to other editions as ../ID/<language>.md.",
              "使用相对图片引用，例如 ![示例指示灯](assets/indicator.png){width=60%}。用 ../ID/<language>.md 链接其他文章版本。"),
        label("Use lowercase letters, digits and hyphens in PNG, JPG, GIF, WebP and SVG base filenames.",
              "PNG、JPG、GIF、WebP 和 SVG 的文件名主体使用小写字母、数字和连字符。"),
        label("Limits are 16 MiB per uploaded file, 48 MiB expanded, 256 entries, 512 KiB per Markdown edition, 64 KiB front matter, and 8 MiB per image.",
              "上传文件上限为 16 MiB，解压后为 48 MiB，最多 256 个条目。每个 Markdown 版本上限为 512 KiB，元数据区块为 64 KiB，每张图片为 8 MiB。"),
        "", label("## Markdown and diagrams", "## Markdown 与图示"), "",
        label("Use headings, emphasis, lists, tables, links, images and fenced code. Use a fenced mermaid block for workflows.",
              "支持标题、强调、列表、表格、链接、图片和围栏代码块。工作流程使用 mermaid 围栏代码块。"),
        label("Mermaid allows up to 32,000 characters and 250 edges. Omit configuration directives and front matter inside the fence.",
              "Mermaid 最多允许 32,000 个字符和 250 条边。代码块内请勿添加配置指令或前置元数据。"),
        label("Use passive UTF-8 SVG with a viewBox or dimensions. Embed raster resources and export HTML labels as SVG text or paths.",
              "使用带 viewBox 或明确尺寸的无活动内容 UTF-8 SVG。嵌入位图资源，并将 HTML 标签导出为 SVG 文本或路径。"),
        label("Mermaid and SVG to PDF use the optional local renderer. Mermaid validation warns if the renderer is unavailable.",
              "渲染 Mermaid 和将 SVG 转换为 PDF 图像时，需要可选的本地渲染器。渲染器缺失时，Mermaid 校验会提示警告。"),
        "", label("## Complete synthetic example", "## 完整的虚构示例"), "",
        chr(96) * 3 + "markdown", "---", json.dumps(example, ensure_ascii=False, indent=2), "---",
    ])
    steps = (
        ["查看虚构工作台的指示灯。", "在示例日志中记录显示状态。", "核对记录与显示是否一致。"]
        if chinese_example else
        ["Check the indicator on the fictional bench.", "Record the displayed status in the sample log.",
         "Verify the recorded value against the display."]
    )
    if not template["sections"]:
        text.extend(["", steps[0]])
    for index, heading in enumerate(template["sections"]):
        text.extend(["", f"## {heading}", "", steps[index % len(steps)]])
    text.append(chr(96) * 3)
    return "\n".join(text) + "\n"
