"""Render portable articles with collection branding."""

import base64
from collections import Counter
from contextlib import suppress
import html
from hashlib import file_digest, sha256
import json
import mimetypes
from pathlib import Path
from posixpath import relpath
import re
import shutil
import subprocess
from unicodedata import normalize
from urllib.parse import quote, unquote, urlencode, urlsplit

from .catalog import DEFAULT_GROUP, PUBLIC_GROUPS, WORKSPACE_GROUPS, category_search_text, public_groups
from .contents import contents_title, static_contents, without_static_contents
from .diagrams import is_mermaid, render_mermaid, render_svg
from .svg import MAX_IMAGE_BYTES
from .pdf import (
    IMAGE_SUFFIXES, export_pdf, inline, pdf_available, pdf_filename, pdf_theme, theme_asset,
    toc_depth,
)
from .fonts import font_notices, web_fonts
from .palette import css, paper_palette, workspace_palette
from .presentation import original_mode, original_pages, original_pdf, presentation
from .site_api import API_VERSION, CATALOG_PATH, ArticleText, SearchText, section_anchors, write_catalog, write_document
from .repository import (
    ARTICLE_ASSET,
    ASSET,
    LIST_FIELDS,
    article_author,
    image_width,
    load_article,
    inline_text,
    pandoc,
)


def esc(value):
    return html.escape(str(value), quote=True)


def article_url(path, page="article"):
    return f"/{page}?" + urlencode({"id": path.parent.name, "language": path.stem})


def image_data(path):
    """Embed a supported local image so the browser needs no separate asset request."""
    if path.suffix.lower() == ".svg":
        return svg_url(render_svg(path).data)
    mime = mimetypes.guess_type(path.name)[0]
    if mime not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
        raise ValueError("Unsupported image format.")
    with path.open("rb") as stream:
        data = stream.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Image exceeds 8 MiB.")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def svg_url(data):
    return "data:image/svg+xml;base64," + base64.b64encode(data).decode("ascii")


def render_body(repo, path, body, link_for=article_url, **options):
    rendered, _ = render_body_parts(repo, path, body, link_for, **options)
    return rendered


def render_body_parts(repo, path, body, link_for, *, strict_diagrams=False, staged=None,
                      hide_generated_captions=False, attachment_name=None, attachment_url=None,
                      contents_depth=0, replace_static_contents=True, knowledge=None, text_only=False):
    """Rewrite local links and images at the AST level before generating HTML."""
    ast = json.loads(pandoc(body, "json"))

    def diagram_error(label, error):
        message = f"{label}: {error}"
        if strict_diagrams:
            raise ValueError(f"{path.name}: {message}") from error
        text = {"t": "Str", "c": message}
        return {"t": "Span", "c": [["", ["diagram-error"], []], [text]]}

    def rewrite(value):
        if isinstance(value, list):
            # Discard author-supplied HTML attributes, including event handlers and styles.
            if (
                len(value) == 3
                and isinstance(value[0], str)
                and isinstance(value[1], list)
                and isinstance(value[2], list)
                and all(isinstance(item, str) for item in value[1])
                and all(isinstance(item, list) and len(item) == 2 for item in value[2])
            ):
                return [value[0], value[1], []]
            return [rewrite(child) for child in value]
        if not isinstance(value, dict):
            return value
        kind = value.get("t")
        if text_only and kind == "Image":
            return {"t": "Span", "c": [["", [], []], rewrite(value["c"][1])]}
        if not text_only and is_mermaid(value):
            try:
                diagram = render_mermaid(value["c"][1])
            except ValueError as error:
                message = diagram_error("Mermaid diagram", error)
                source = {"t": "CodeBlock", "c": [["", ["mermaid"], []], value["c"][1]]}
                return {"t": "Div", "c": [["", [], []], [{"t": "Para", "c": [message]}, source]]}
            image = {"t": "Image", "c": [
                ["", ["technical-diagram"], []], [{"t": "Str", "c": diagram.description}],
                [svg_url(diagram.data), ""],
            ]}
            return {"t": "Para", "c": [image]}
        if kind in ("RawBlock", "RawInline"):
            return (
                {"t": "Div", "c": [["", [], []], []]}
                if kind == "RawBlock"
                else {"t": "Str", "c": value["c"][1]}
            )
        if kind in ("Image", "Link"):
            content = value["c"]
            width = None
            if kind == "Image":
                try:
                    width = image_width(content[0])
                except ValueError:
                    # Keep the article readable while Validation reports the bad width.
                    pass
            try:
                parts = urlsplit(content[-1][0])
                relative = unquote(parts.path)
                if Path(relative).is_absolute() and not parts.scheme:
                    raise ValueError
                if kind == "Image":
                    candidate = (path.parent / relative).resolve()
                    allowed = repo.path(
                        "articles", path.parent.name, "assets"
                    ).resolve()
                    if (
                        parts.scheme
                        or parts.netloc
                        or candidate.parent != allowed
                        or not ASSET.fullmatch(candidate.name)
                    ):
                        raise ValueError
                    asset = staged / "assets" / candidate.name if staged is not None else candidate
                    content[-1][0] = image_data(asset)
                elif parts.scheme in ("http", "https", "mailto"):
                    pass
                elif parts.scheme or parts.netloc:
                    raise ValueError
                elif relative:
                    candidate = (path.parent / relative).resolve()
                    if (attachment_name and candidate.name == attachment_name
                            and candidate.parent == (path.parent / "assets").resolve()):
                        if not attachment_url:
                            raise ValueError
                        content[-1][0] = attachment_url
                        return {"t": kind, "c": rewrite(content)}
                    if (
                        not candidate.is_relative_to(repo.path("articles").resolve())
                        or candidate.parent.parent != repo.path("articles").resolve()
                        or candidate.suffix != ".md"
                        or not (staged / candidate.name if staged is not None
                                and candidate.parent == path.parent else candidate).is_file()
                    ):
                        raise ValueError
                    fragment = (
                        "#" + quote(unquote(parts.fragment)) if parts.fragment else ""
                    )
                    url = link_for(candidate)
                    if url is None:
                        raise ValueError
                    content[-1][0] = url + fragment
            except (OSError, ValueError) as error:
                if kind == "Image" and re.search(r"\.svg(?:[?#]|$)", unquote(content[-1][0]), re.I):
                    problem = error if str(error) else "Use an SVG in this article's assets directory."
                    return diagram_error(f"SVG {content[-1][0]}", problem)
                return {"t": "Span", "c": [["", [], []], rewrite(content[1])]}
            rendered = rewrite(content)
            if width is not None:
                rendered[0][2] = [["width", width]]
            return {"t": kind, "c": rendered}
        return {key: rewrite(child) for key, child in value.items()}

    blocks = ast["blocks"]
    contents = ""
    if contents_depth and replace_static_contents:
        blocks = without_static_contents(blocks, static_contents(blocks, contents_depth))
    if knowledge is not None:
        intro = section_anchors(blocks)
    if contents_depth and not any(contents_title(block) for block in blocks):
        contents = contents_navigation(blocks, contents_depth, path.stem)
    if hide_generated_captions:
        filtered = []
        for index, block in enumerate(blocks):
            previous = blocks[index - 1] if index else {}
            if (block["t"] in ("Para", "Plain") and previous.get("t") in ("Para", "Plain")
                    and any(node["t"] == "Image" for node in previous["c"])
                    and re.fullmatch(r"(?:figure|image|page|图|第)\s*[0-9]+(?:\s*页)?[.:]?",
                                     inline_text(block["c"]).strip(), re.I)):
                continue
            filtered.append(block)
        blocks = filtered
    if hasattr(knowledge, "capture"):
        knowledge.capture(blocks, intro, link_for(path))
    ast["blocks"] = rewrite(blocks)
    try:
        rendered = subprocess.run(
            ["pandoc", "--sandbox", "--from=json", "--to=html5", "--wrap=none"],
            input=json.dumps(ast),
            encoding="utf-8",
            capture_output=True,
            check=True,
            timeout=15,
        ).stdout
    except subprocess.SubprocessError as error:
        raise ValueError("Could not render the article.") from error
    # Pandoc emits native task checkboxes. Publications show their saved state.
    rendered = re.sub(
        r'(<input type="checkbox")(?=[\s/>])(?![^>]*\sdisabled\b)',
        r'\1 disabled',
        rendered,
    )
    if knowledge is not None:
        knowledge.extract(rendered, intro)
        if knowledge.sections and knowledge.sections[0]["level"] == 0:
            rendered = f'<span id="{intro}"></span>' + rendered
    return rendered, contents


def contents_navigation(blocks, depth, language):
    links = []
    for block in blocks:
        if block["t"] != "Header":
            continue
        level, (anchor, _, _), inlines = block["c"]
        if level <= depth and anchor and (title := " ".join(inline(inlines).split())):
            links.append(f'<li><a href="#{quote(anchor, safe="")}">{esc(title)}</a></li>')
    if not links:
        return ""
    title = "目录" if language.lower().startswith("zh") else "Contents"
    return (
        f'<nav class="publication-contents" aria-label="{title}">'
        f'<strong>{title}</strong><ul>{"".join(links)}</ul></nav>'
    )


def contents_options(repo, template):
    article = template.get("presentation", "article") == "article"
    return {
        "contents_depth": toc_depth(repo) if template.get("html_toc", article) else 0,
        "replace_static_contents": template.get("replace_static_contents", True),
    }


def original_document(repo, path, metadata, link):
    if not original_mode(repo, metadata):
        return ""
    chinese = path.stem.lower().startswith("zh")
    title = "原始 PDF" if chinese else "Original PDF"
    download = f'<p><a href="{esc(link)}">{title}</a></p>' if link else ""
    try:
        pages, count = original_pages(original_pdf(repo, path, metadata))
    except (ValueError, OSError) as error:
        return f'<section class="original-document"><h2>{title}</h2>{download}<p>{esc(error)}</p></section>'
    items = []
    for number, page in enumerate(pages, 1):
        encoded = base64.b64encode(page).decode("ascii")
        label = f"原始 PDF 第 {number} 页" if chinese else f"Original PDF page {number}"
        items.append(f'<figure class="original-page" data-image-viewer>'
                     f'<img src="data:image/png;base64,{encoded}" alt="{label}" loading="lazy"></figure>')
    note = f"<p>{len(pages)} / {count}</p>" if len(pages) < count else ""
    return f'<section class="original-document"><h2>{title}</h2>{download}{note}{"".join(items)}</section>'


def branded_article(repo, path, link_for=article_url, *, article=None, rendered=None, document_detail="",
                    original_link=None, contents="", show_original_link=True, citable=False,
                    include_original_preview=True):
    metadata, body = article if article is not None else load_article(path)
    template = presentation(repo, metadata)
    mode = template.get("presentation", "article")
    theme = pdf_theme(repo, metadata) if mode == "article" else {}
    attachment = article_url(path, "pdf") if original_link is None else original_link
    if rendered is None:
        rendered, contents = render_body_parts(
            repo, path, body, link_for, hide_generated_captions=mode != "article",
            attachment_name=metadata.get("original_pdf") if mode == "original-pdf" else None,
            attachment_url=attachment, knowledge=ArticleText() if citable else None,
            **contents_options(repo, template),
        )
    brand = repo.config["branding"]
    article_style = css(paper_palette(brand))
    logo = ""
    show_name = not brand.get("logo") or brand.get("show_name", True)
    if brand.get("logo"):
        logo_path = repo.path("branding", Path(brand["logo"]).name)
        alt = "" if show_name else brand["name"]
        logo = f'<img class="logo" src="{esc(image_data(logo_path))}" alt="{esc(alt)}">'
    name = f'<div>{esc(brand["name"])}</div>' if show_name else ""
    chinese = str(metadata.get("language", "")).lower().startswith("zh")
    status = metadata.get("status", "")
    labels = ("文章编号", "修订版", "更新日期", "状态", "作者", "源文档修订日期") if chinese else (
        "Article number", "Revision", "Updated", "Status", "Author", "Source revision date"
    )
    if isinstance(status, str):
        status = ({"draft": "草稿", "published": "已发布", "retired": "已停用"}.get(status, status)
                  if chinese else status.capitalize())
    values = (metadata.get("id"), metadata.get("revision"), metadata.get("updated_on"), status,
              article_author(metadata), metadata.get("source_revision_date"))
    details = "".join(
        f'<div><dt>{label}</dt><dd>{esc(value)}</dd></div>'
        for label, value in zip(labels, values) if value is not None and value != ""
    )
    metadata_html = f'<dl class="publication-details document-control">{details}</dl>' if details else ""
    description = f'<p>{esc(metadata["description"])}</p>' if metadata.get("description") else ""
    related = []
    targets = metadata.get("related", [])
    if isinstance(targets, list):
        for target in targets:
            if not isinstance(target, str):
                continue
            try:
                other = repo.article_path(target, path.stem)
                if not other.is_file():
                    other = next(iter(sorted(other.parent.glob("*.md"))), other)
                other = repo.article_path(target, other.stem)
                other_metadata, _ = load_article(other)
                url = link_for(other)
                if url is None:
                    continue
                related.append(
                    f'<a href="{esc(url)}">{esc(other_metadata.get("title", target))}</a>'
                )
            except (OSError, ValueError):
                continue
    related_html = ""
    if related:
        label = "相关文章" if chinese else "Related articles"
        related_html = (
            f"<aside><strong>{label}</strong> · " + " · ".join(related) + "</aside>"
        )
    settings = repo.config.get("publishing", {})
    if mode == "article" and "html_cover_image" in settings:
        image = settings["html_cover_image"]
        if image is None:
            theme.pop("cover_image", None)
        else:
            theme["cover_image"] = str(theme_asset(repo, image, IMAGE_SUFFIXES))
    pictures = {}
    for key in ("header_image", "footer_image", "cover_image"):
        pictures[key] = (
            f'<img class="publication-art {key}" src="{esc(image_data(Path(theme[key])))}" alt="">'
            if key in theme
            else ""
        )
    note = (f'<p class="cover-note">{esc(metadata["cover_note"])}</p>' if metadata.get("cover_note") else "")
    original = (original_document(repo, path, metadata, attachment if show_original_link else "")
                if include_original_preview else "")
    compact = " publication-compact" if mode != "article" else ""
    return f'''<article class="publication{compact}" style="{esc(article_style)}" lang="{esc(metadata.get("language", ""))}">
{pictures["header_image"]}<header>{logo}{name}
<h1>{esc(metadata.get("title", path.parent.name))}</h1>
{description}{metadata_html}{document_detail}{note}</header>
{pictures["cover_image"]}{original}{contents}{rendered}
{related_html}{pictures["footer_image"]}</article>'''


def published_articles(repo, *, strict=False):
    for path, metadata, body, error in repo.scan():
        if error and strict:
            raise ValueError(f"Cannot read {path.relative_to(repo.root)}: {error}")
        if error or metadata.get("status") != "published":
            continue
        if repo.article_path(path.parent.name, path.stem) != path:
            raise ValueError(f"Invalid article location: {path.name}")
        yield path, metadata, body


def new_export_folder(repo, destination):
    resolved = destination.resolve()
    if resolved.is_relative_to(repo.root) and any(
        resolved.is_relative_to(repo.path(folder).resolve())
        for folder in ("articles", "registry", "branding")
    ):
        raise ValueError("Choose an output folder outside the collection's source folders.")
    destination.mkdir()


def export_pdfs(repo, destination):
    """Write a flat folder of branded PDFs for published editions."""
    editions = list(published_articles(repo, strict=True))
    if not editions:
        raise ValueError("There are no published articles to export.")
    counts = Counter(path.parent.name for path, _, _ in editions)
    planned = {}
    filenames = set()
    for path, metadata, body in editions:
        article_id = path.parent.name
        title = metadata.get("title") or article_id
        if counts[article_id] > 1:
            title = f"[{path.stem}] {title}"
        name = pdf_filename(article_id, title)
        folded = normalize("NFC", name).casefold()
        if folded in filenames:
            raise ValueError(f"Multiple editions would export to {name}. Check their IDs and languages.")
        filenames.add(folded)
        planned[name] = (path, (metadata, body))
    new_export_folder(repo, destination)
    created = []
    try:
        for name, (path, article) in planned.items():
            try:
                data = export_pdf(repo, path, article=article)
                output = destination / name
                with output.open("xb") as stream:
                    created.append(output)
                    stream.write(data)
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise ValueError(
                    f"Could not export PDF for {path.parent.name} ({path.stem}): {error}"
                ) from error
    except BaseException:
        for output in created:
            with suppress(OSError):
                output.unlink()
        with suppress(OSError):
            destination.rmdir()
        raise
    return len(planned)


def site_editions(repo, include_pdfs, *, strict=False):
    published = {}
    assets = {}
    for path, metadata, body in published_articles(repo, strict=strict):
        if path.parent not in assets:
            asset_folder = repo.path("articles", path.parent.name, "assets")
            fingerprints = []
            for asset in sorted(asset_folder.glob("*")):
                if (
                    ARTICLE_ASSET.fullmatch(asset.name)
                    and asset.is_file()
                    and not asset.is_symlink()
                ):
                    with asset.open("rb") as stream:
                        fingerprints.append(
                            [asset.name, file_digest(stream, "sha256").hexdigest()]
                        )
            assets[path.parent] = fingerprints
        stem = f"articles/{path.parent.name}/{path.stem}"
        record = {
            "id": path.parent.name,
            "language": path.stem,
            "title": metadata.get("title") or path.parent.name,
            "revision": metadata.get("revision"),
            "html": f"{stem}.html",
            "source_sha256": sha256(
                json.dumps(
                    [metadata, body, assets[path.parent]], sort_keys=True
                ).encode("utf-8")
            ).hexdigest(),
        }
        if isinstance(metadata.get("translation_of"), str):
            record["translation_of"] = metadata["translation_of"]
            record["source_revision"] = metadata.get("source_revision")
        if include_pdfs:
            record["pdf"] = f"{stem}.pdf"
        note = metadata.get("release_note")
        if isinstance(note, str) and note.strip():
            record["release_note"] = note.strip()
        published[path.resolve()] = record
    folders = {item["id"] for item in published.values()}
    if len({name.casefold() for name in folders}) != len(folders):
        raise ValueError("Published article IDs must have distinct folder names.")
    if len({item["html"].casefold() for item in published.values()}) != len(published):
        raise ValueError("Two published editions would use the same HTML path.")
    return published


def export_html(repo, destination, *, include_pdfs=True, include_api=False, release=None, published=None):
    """Build a portable site with relative links to articles and their PDFs."""

    if published is None:
        published = site_editions(repo, include_pdfs)
    brand = repo.config["branding"]
    workspace = repo.config.get("workspace", {})
    name = workspace.get("name") or brand["name"]
    logo = ""
    if logo_name := workspace.get("logo") or brand.get("logo"):
        asset = theme_asset(repo, logo_name, IMAGE_SUFFIXES)
        logo = f'<img src="{esc(image_data(asset))}" alt="">'
    show_name = not logo or workspace.get("show_name", True)
    site_style = workspace_palette(workspace, brand)
    home_language = repo.config["languages"][0]
    chinese = home_language.lower().startswith("zh")
    search_script = (
        Path(__file__).with_name("site_search.js").read_text(encoding="utf-8")
    )
    script_hash = base64.b64encode(
        sha256(search_script.encode("utf-8")).digest()
    ).decode("ascii")
    font_css, font_assets = web_fonts(repo, lambda name: f"fonts/{name}")
    for notice in font_notices(repo.config.get("publishing", {})):
        font_assets[notice] = theme_asset(repo, notice, {".txt"}).read_bytes()

    def link_for(path, start="."):
        resolved = path.resolve()
        return (
            quote(relpath(published[resolved]["html"], start))
            if resolved in published
            else None
        )

    viewer_script = Path(__file__).with_name("image-viewer.js").read_text(encoding="utf-8")
    viewer_hash = base64.b64encode(sha256(viewer_script.encode("utf-8")).digest()).decode("ascii")

    def page(title, content, language, stylesheet="style.css", homepage=False):
        scripts = ((search_script, script_hash) if homepage else
                   (viewer_script, viewer_hash) if "data-image-viewer" in content else None)
        script_policy = f"; script-src 'sha256-{scripts[1]}'" if scripts else ""
        script = f"<script>{scripts[0]}</script>" if scripts else ""
        layout = "reader-home" if homepage else "reader-article"
        api_link = (
            f'<link rel="alternate" type="application/json" href="{CATALOG_PATH}">'
            if include_api and stylesheet == "style.css" else ""
        )
        fonts_link = (
            f'<link rel="stylesheet" href="{esc(stylesheet.removesuffix("style.css") + "fonts.css")}">'
            if font_css and not homepage
            else ""
        )
        return f"""<!doctype html><html lang="{esc(language)}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self' 'unsafe-inline'; img-src data:; font-src 'self'; base-uri 'none'; form-action 'none'{script_policy}">
<title>{esc(title)}</title><link rel="stylesheet" href="{esc(stylesheet)}">{fonts_link}{api_link}
</head><body class="reader-site" style="{esc(site_style)}"><main class="{layout}">{content}</main>{script}</body></html>"""

    if include_pdfs and not pdf_available() and any(not original_mode(repo, load_article(path)[0]) for path in published):
        raise ValueError(
            "Install PDF support with python -m pip install -r requirements-pdf.txt "
            "or use --html-only."
        )
    new_export_folder(repo, destination)
    try:
        (destination / "style.css").write_bytes(
            Path(__file__).with_name("style.css").read_bytes()
        )
        assets = []
        if font_css:
            (destination / "fonts.css").write_text(font_css, encoding="utf-8")
            assets.append("fonts.css")
        if font_assets:
            (destination / "fonts").mkdir()
            for asset, data in font_assets.items():
                (destination / "fonts" / asset).write_bytes(data)
                assets.append(f"fonts/{asset}")
        entries = []
        api_entries = []
        index_links = {}
        for path, edition in published.items():
            title = edition["title"]
            language = edition["language"]
            output = destination / edition["html"]
            output.parent.mkdir(parents=True, exist_ok=True)
            article_folder = output.parent.relative_to(destination).as_posix()
            index_download = article_download = ""
            article = load_article(path)
            metadata, body = article
            if metadata.get("status") != "published":
                raise ValueError(f"{path.parent.name} changed during export. Publish again after editing.")
            groups = public_groups({**metadata, "language": language}, repo.category_aliases)
            template = presentation(repo, metadata)
            mode = template.get("presentation", "article")
            original = mode == "original-pdf"
            if include_pdfs:
                pdf_path = output.with_suffix(".pdf")
                try:
                    pdf_path.write_bytes(export_pdf(repo, path, article=article))
                except (OSError, ValueError, KeyError, TypeError) as error:
                    raise ValueError(
                        f"Could not export PDF for {path.parent.name} ({path.stem}): {error}"
                    ) from error
                label = (
                    "下载 PDF" if path.stem.lower().startswith("zh") else "Download PDF"
                )
                if original:
                    label = "下载原始 PDF" if path.stem.lower().startswith("zh") else "Download original PDF"
                index_pdf = quote(pdf_path.relative_to(destination).as_posix())
                filename = esc(pdf_filename(edition["id"], title))
                index_download = f'<a class="reader-pdf" href="{esc(index_pdf)}" download="{filename}">{label}</a>'
                article_download = f'<a class="reader-pdf" href="{esc(quote(pdf_path.name))}" download="{filename}">{label}</a>'

            def article_link(other):
                return link_for(other, article_folder)

            attachment = quote(pdf_path.name) if "pdf" in edition else ""
            readable = ArticleText() if include_api else None
            body_html, contents = render_body_parts(
                repo, path, body, article_link, strict_diagrams=True,
                hide_generated_captions=mode != "article",
                attachment_name=metadata.get("original_pdf") if mode == "original-pdf" else None,
                attachment_url=attachment, knowledge=readable, **contents_options(repo, template),
            )
            article_html = branded_article(
                repo, path, article_link, article=article, rendered=body_html,
                original_link=attachment, contents=contents, show_original_link=not original,
            )
            if include_api:
                api_entries.append(
                    write_document(destination, edition, metadata, groups, readable)
                )
            visible = SearchText()
            visible.feed(article_html)
            category_text = category_search_text(groups["categories"], repo.category_aliases)
            search_text = " ".join(
                [*visible.parts, edition["id"], language, category_text]
                + [str(metadata.get(key, "")) for key in LIST_FIELDS]
            )
            description = metadata.get("description")
            summary = f"<p>{esc(description)}</p>" if description else ""
            link = f'<a href="{esc(link_for(path))}">{esc(title)}</a>'
            index_links[edition["html"]] = link
            entries.append(
                f'<li data-search="{esc(search_text)}" data-groups="{esc(json.dumps(groups, ensure_ascii=False))}">'
                f'<div><h3>{link}</h3>'
                f'<span class="reader-meta">{esc(edition["id"])} · {esc(language)}</span>'
                f"{summary}</div>{index_download}</li>"
            )
            back = "所有文章" if language.lower().startswith("zh") else "All articles"
            site_name = f'<span>{esc(name)}</span>' if show_name else ""
            content = (
                f'<nav class="actions" aria-label="{esc(back)}">'
                f'<a class="reader-site-home" href="../../index.html" aria-label="{esc(back + " · " + str(name))}">'
                f"{logo}{site_name}</a>{article_download}</nav>{article_html}"
            )
            output.write_text(
                page(title, content, language, "../../style.css"), encoding="utf-8"
            )
        no_articles = "暂无已发布的文章。" if chinese else "No published articles."
        listing = (
            '<ul id="reader-list" class="reader-list">' + "".join(entries) + "</ul>"
            '<div id="reader-groups"></div>'
            if entries
            else f"<p>{no_articles}</p>"
        )
        bulletin = []
        for change in (release or {}).get("recent_changes", []):
            day = esc(change["date"])
            labels = ("新增", "更新") if chinese else ("New", "Updated")
            label = labels[0] if change["kind"] == "new" else labels[1]
            link = index_links[change["html"]]
            note = f"<p>{esc(change['note'])}</p>" if change.get("note") else ""
            bulletin.append(
                f'<li><span class="reader-meta"><time datetime="{day}">{day}</time> · {label}</span>{link}{note}</li>'
            )
        updates = "最新动态" if chinese else "What’s new"
        whats_new = (
            f'<aside class="reader-updates"><h2>{updates}</h2><ul>'
            + "".join(bulletin)
            + "</ul></aside>"
            if bulletin
            else ""
        )
        search_label, placeholder, result_count, empty, heading = (
            (
                "搜索文章",
                "按标题、编号或正文搜索",
                "找到 {count} 个结果",
                "没有匹配的文章。",
                "文章",
            )
            if chinese
            else (
                "Search articles",
                "Search by title, ID, or text",
                "Matching articles ({count})",
                "No matching articles.",
                "Articles",
            )
        )
        group_label, all_articles, unspecified = (
            ("分组方式", "不分组", "未指定") if chinese else ("Group by", "None", "Unspecified")
        )
        default_group = DEFAULT_GROUP if repo.default_group in WORKSPACE_GROUPS else repo.default_group
        group_options = []
        for field, labels in PUBLIC_GROUPS.items():
            selected = " selected" if field == default_group else ""
            group_options.append(f'<option value="{field}"{selected}>{esc(labels[int(chinese)])}</option>')
        search = f'''<form id="reader-search" class="reader-search" role="search" hidden>
<label for="reader-query">{search_label}</label>
<input id="reader-query" type="search" placeholder="{placeholder}">
<label for="reader-group">{group_label}</label>
<select id="reader-group" data-unspecified="{unspecified}">
<option value="">{all_articles}</option>{"".join(group_options)}</select>
<p role="status" data-count="{result_count}" data-empty="{empty}"></p></form>'''
        heading_class = "" if show_name else ' class="visually-hidden"'
        content = (
            f'<header class="reader-hero">{logo}<h1{heading_class}>{esc(name)}</h1>{search if entries else ""}</header>'
            f'<div class="reader-layout"><section><h2>{heading}</h2>{listing}</section>{whats_new}</div>'
        )
        (destination / "index.html").write_text(
            page(name, content, home_language, homepage=bool(entries)), encoding="utf-8"
        )
        manifest = {
            "version": 1,
            "editions": list(published.values()),
            **(release or {}),
        }
        if include_api:
            write_catalog(destination, api_entries, release)
            manifest["api_version"] = API_VERSION
        if assets:
            manifest["font_assets"] = assets
        (destination / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except BaseException:
        shutil.rmtree(destination)
        raise
