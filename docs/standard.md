# KB Forge Documentation Standard

Version 0.1 · English · [简体中文](standard.zh-CN.md)

This specification defines a collection that can be edited and read using ordinary tools. **Required** describes the collection contract. **Configurable** means the project owner chooses a value in `kbforge.yaml`.

## Collection layout

| Path | Contents |
| --- | --- |
| `kbforge.yaml` | Required configuration for IDs, languages, templates, and branding |
| `registry/ids.yaml` | Reserved IDs as keys, with reservation dates as values |
| `articles/<id>/<language>.md` | Required location for each article edition |
| `articles/<id>/assets/` | Shared images for the language editions of one article |
| `branding/` | Optional branding image referenced by configuration |

Use UTF-8. Configuration, the registry, and front matter use JSON object syntax, which is valid YAML 1.2. KB Forge accepts this subset. Keep the two front matter delimiters as standalone `---` lines. The body uses GitHub-flavored Markdown, including headings, lists, tables, code, and relative links. The branded viewer strips raw HTML and renders supported local images. See [a complete English article](../example/articles/FIELD-000001/en-US.md) and [its Chinese edition](../example/articles/FIELD-000001/zh-CN.md).

Use the workspace’s collection settings to preview changes to `kbforge.yaml`. The optional `default_review_days` accepts an integer from 1 to 3,650. It suggests a next review date when creating a draft or recording a review. Existing deadlines remain as stored. See [collection settings and recovery](phase-3.md#use-the-collection-manager).

## Article metadata

| Field | Requirement |
| --- | --- |
| `id` | Permanent identifier, matching the directory. Use 1–80 ASCII letters, digits, hyphens or underscores, beginning with a letter or digit. |
| `language` | Configured language tag such as `en-US` or `zh-CN`, matching the filename stem exactly |
| `title`, `owner` | Required nonempty strings |
| `author` | Optional author name. HTML shows it below the title, and PDF shows it before the article body unless a custom cover places it. The name also appears in PDF properties. |
| `type` | Required template key from `kbforge.yaml` |
| `status` | `draft`, `published`, or `retired` |
| `revision` | Positive integer. Increase it when an edition changes. |
| `updated_on` | Required date in `YYYY-MM-DD` |
| `review_on` | Next review deadline in `YYYY-MM-DD`. A missing date produces a warning. New deadlines must be today or later. Imports may preserve historical deadlines. |
| `description` | Optional summary |
| `products`, `categories`, `regions`, `countries`, `tags` | Optional arrays of nonempty strings |
| `related` | Optional array of other article IDs |
| `translation_of`, `source_revision` | Required on translations. Name the source language of the same article and record the exact source revision used. |

The workspace gives a new template draft an internal `_kbforge_initial_body_sha256` marker. Its first changed save in KB Forge records revision 1 and removes the marker. For first authoring in an external editor, remove the marker and retain revision 1. Subsequent edits use the normal revision rules.

A template specifies the required second-level Markdown headings. Heading names can be configured separately for each language, as shown in the demo configuration. The validator checks structure, date and translation status, and file references. Review the technical steps and the meaning of the translation before publishing.

### Catalog grouping and category aliases

The workspace and published site open grouped by category. To change the default or consolidate category names, merge an optional top-level `catalog` object into `kbforge.yaml`.

The workspace Catalog shows 25 language editions per page. Search, filters, and sorting apply across the collection. Grouping applies within each results page. Use the numbered links or **Go to page** to move within the current results. With browser storage available, selections for bulk editing and Markdown export can span pages in the same filtered view.

```json
{
  "catalog": {
    "default_group": "categories",
    "category_aliases": {
      "Room displays": ["Display screens", "Room monitors"],
      "Cabling": []
    }
  }
}
```

Use `categories`, `products`, `type`, `language`, `tags`, `regions`, `countries`, or `none`. The workspace also accepts `owner`, `status`, and `review_on`. When one of these is selected as the default, the published site opens grouped by category. Readers and editors can still choose another grouping for the current view.

Each key under `category_aliases` is the category name to display. Its list contains alternate names. Matching ignores case and extra whitespace. Each name or alias can belong to one category. An empty list adds a category to the editor suggestions, which also include existing category names. In the article editor, type to filter suggestions and select an existing value, or press Enter to add a new value. Paste comma-separated values to add several at once. Each selected category, product, region, country, tag, or related article appears with a Remove button. Search related articles by ID or title. A selection stores the article ID and preserves its position in the list. **Owner** also suggests existing values. Select one owner or type a new name or team. Choosing another owner replaces the current one.

Restart the workspace and export the site again to apply the settings. Search matches both the chosen name and its aliases. The workspace saves the chosen names when you create an article or change its Categories field. Existing Markdown can keep its original category values. The published API reports the chosen names in `groups.categories` after an export with `--include-api`.

### Custom metadata fields

Add an optional top-level `metadata_fields` object to the collection's `kbforge.yaml`. Merge this example into the existing configuration and restart KB Forge.

```json
{
  "metadata_fields": {
    "internal": {"type": "boolean", "label": "Internal", "default": false},
    "legacy_id": {"type": "integer", "label": "Legacy ID"},
    "audience": {"type": "string", "label": "Audience"}
  }
}
```

- Use the same character rules as for article IDs for field keys, and choose keys unused by KB Forge's built-in metadata. Use the optional `label` to set the name shown in the editor. Otherwise, the editor displays the key.
- Use `boolean` for `true` and `false`, `integer` for whole numbers such as `37`, or `string` for nonblank, single-line text. Both the optional `default` and any stored value must match the declared type. Use JSON literals for booleans and integers.
- Each field appears on **New article** and **Edit article**, and its value is saved under its own key in that language edition's Markdown front matter. Defaults prefill new editions, including new translations. Existing editions stay as saved. Clear a text or integer field or choose **Not set** for a boolean to omit its key. Choosing **False** stores `false`.
- Existing metadata without a definition stays in the article when you save it. If you define a field already used in your articles, the validator checks any existing values against the new type.

The example `internal` flag records intended audience. Site inclusion continues to follow article status and the publishing settings.

## Permanent IDs, translations, and regions

Choose `identifiers.prefix`, `separator` (`-` or `_`), `digits` (1–12), and `start` (a positive integer). After reservation, keep the ID when a title, region, or other metadata changes. Keep registry entries when articles are retired or removed. This prevents reusing their IDs. New settings apply to newly reserved IDs. Historical and imported IDs can use earlier formats if they satisfy the permanent ID syntax.

Each ID has one source edition and at most one edition per language. Save the first authored revision before creating a translation from a new workspace draft. To translate, retain the ID, create another language file, and record the source language and revision. When the source changes, the validator warns until the translation is reviewed and its `source_revision` is updated. Any configured language may be the source. A single-language article is valid.

Express applicability through `regions` and `countries`. A global article can use `["Global"]`. Give a regional addendum its own ID and link it to the global article using `related` and a relative Markdown link. A standalone regional procedure can declare its own applicability. The language tag identifies the language of the text.

## Images, links, and branding

Store images under the article's `assets/` directory. Use lowercase ASCII letters and digits with optional hyphens, and a `.png`, `.jpg`, `.gif`, `.webp`, or `.svg` suffix. Write relative references such as `![HDMI 1 selected](assets/input-selector.png)`. Use alternative text to convey what the image shows in the language of the edition. The uploader keeps the image bytes and adds a numeric suffix if the filename is taken. Short names make paths easier to read and move.

You can add a Pandoc image width hint immediately after the image reference. Use a whole percentage of the available width from `1%` to `100%`, or a pixel width from `1px` to `10000px`. Both `{width=200px}` and `{width=200}` mean 200 pixels. HTML and PDF preserve proportions and cap the width at the available space. In PDF, 96 pixels equal 72 points, and tall images can be scaled down further to fit the page. Plain GFM viewers may show the width hint as text beside the image.

```markdown
1. Select the input.

   ![HDMI 1 selected](assets/input-selector.png){width=60%}
```

Indent the image to the list item's text column and leave a blank line before it. This keeps the image within the same list item.

Link to another edition with a relative path such as `../FIELD-000002/en-US.md`. External text links can use HTTP, HTTPS or mailto. Configure `branding.name`, an optional six-digit hex `color`, and an optional image filename `logo` in `kbforge.yaml`. Keep branding separate from article prose.

## Technical diagrams

Use **Mermaid** for logical relationships, architecture, workflows and decision trees. Use **SVG** for spatial layouts, cabinets, wiring and other precise illustrations. Use **PNG, JPEG, GIF or WebP** for photographs and screenshots.

Select **Mermaid** in the editor toolbar or write a fenced `mermaid` block. Flowcharts, sequences, states and entity-relationship diagrams use the same local renderer in Split, Preview, the saved article and exports. An optional `accTitle:` supplies alternative text. Preview and Validation show source errors. Give long labels room or split a dense diagram into smaller ones.

```mermaid
flowchart TD
    A[Check the indicator · 检查指示灯] --> B{Is it lit? · 是否亮起？}
    B -->|Yes| C[Record the result]
    B -->|No| D[Check the cable]
```

Attach an SVG through **Images** or drag it into the editor. Keep its source under `assets/` and use a relative link with alternative text and an optional width.

```markdown
![Fictional cabinet and cable route](assets/cabinet.svg){width=70%}
```

Use plain UTF-8 SVG with a `viewBox` or explicit dimensions. In Inkscape, save as Plain SVG and embed linked raster images. In draw.io, use SVG text labels or convert text to paths when exact placement or a custom font matters. HTML labels inside `foreignObject` are omitted. The rendered copy strips scripts, event handlers, links, animation, external resources and unsupported CSS. Internal markers, gradients and references to local SVG elements are supported. Mermaid uses strict mode with SVG text labels and rejects per-diagram configuration directives. The source Markdown and SVG files remain unchanged and travel with Markdown packages and backups.

SVGs and Mermaid stay vector in HTML and are embedded as self-contained images. Branded PDFs use proportional PNGs up to 2,880 pixels on the longest side and fit diagrams within a page. Original diagrams are limited to 8 MiB for SVG and 32,000 characters and 250 edges for Mermaid. With the local diagram packages installed, KB Forge can embed matching Noto Sans SC font subsets for Chinese characters. An authored SVG's explicit fonts can still depend on the viewing system. Use paths when an illustration must preserve exact appearance across machines.

### Install offline rendering support

Install Node.js 22.12 or later and a local Chrome or Chromium on the authoring or build machine. From the checkout, copy the checked-in package manifest and lockfile to a tool directory outside the repository and install the pinned packages once. Use a supported Chrome or Chromium with its sandbox enabled.

**macOS and Linux**

```sh
mkdir -p "$HOME/.local/share/kbforge-diagrams"
cp package.json package-lock.json "$HOME/.local/share/kbforge-diagrams/"
(cd "$HOME/.local/share/kbforge-diagrams" && npm ci --ignore-scripts)
export KBFORGE_DIAGRAM_DEPS="$HOME/.local/share/kbforge-diagrams"
```

**Windows PowerShell**

```powershell
$env:KBFORGE_DIAGRAM_DEPS = Join-Path $env:LOCALAPPDATA 'KBForge\diagrams'
New-Item -ItemType Directory -Force -Path $env:KBFORGE_DIAGRAM_DEPS | Out-Null
Copy-Item package.json, package-lock.json -Destination $env:KBFORGE_DIAGRAM_DEPS
Push-Location $env:KBFORGE_DIAGRAM_DEPS
npm.cmd ci --ignore-scripts
Pop-Location
```

Start KB Forge from the same shell. If the browser is outside its standard location, set `KBFORGE_CHROME` to the browser executable. For a service, set both environment variables in the service account's launch configuration. The initial install needs the npm registry or a populated npm cache. Later rendering uses local packages, and the isolated rendering browser blocks network requests. Static exports and PDFs need no diagram software on the reader's machine. Plain SVG in HTML and Markdown-only transfers can work without the renderer. Validation warns when it cannot check Mermaid syntax because the renderer is missing.

## Lifecycle and portability

1. Create a draft and reserve an ID. Set an owner and review date.
2. Complete the template, check assets and links, run validation, and have someone verify the procedure. Set the status to `published` when ready to distribute.
3. Increment the revision and update the date after a change. Review any translations that reference an older source revision.
4. Set obsolete editions to `retired`. Retain the ID reservation.

To move a collection, copy the entire directory, including its registry and assets. Open the Markdown files in any text editor. To edit manually, preserve the layout and metadata, increment the edition's revision, and keep relative links working. To import an existing ID, place the editions under that ID, check for collisions, and record the reservation in `registry/ids.yaml`. A Markdown renderer and its print functionality can publish articles independently. Reapply branding through the replacement renderer's theme.

KB Forge reserves IDs on the local filesystem using an exclusive lock file. A failed write after allocation may leave a reserved ID without an article. Keep that reservation. If an interrupted process leaves `registry/allocate.lock`, remove the lock only after confirming no writer is active. Distributed ID allocation and automatic migration from other formats are outside version 0.1. Keep one active writer per collection.

## Branded publishing

The optional `publishing` object in `kbforge.yaml` describes the output, using ordinary filenames and settings. Place its assets under `branding/`. The article source and theme require no executable files in the collection.

| Setting | Meaning |
| --- | --- |
| `branding.logo` | Existing collection logo |
| `publishing.cover_image` | Artwork for the generated cover, which also shows the article title, ID, revision, and update date |
| `publishing.html_cover_image` | Optional artwork for the browser article view and static HTML export. Omit to reuse `cover_image`, or set to `null` to hide cover artwork in HTML. The PDF cover uses its own settings. |
| `publishing.header_image`, `publishing.footer_image` | Optional page artwork, repeated in paginated PDF output and shown once each in HTML |
| `publishing.paper` | `Letter` (default) or `A4` |
| `publishing.pdf_layout` | `standard` (default) or `centered-tiles` for a centered cover panel and labels inside the page-edge bands |
| `publishing.body_font_size` | Paginated PDF body size in points, 8 to 18. Default is 11. |
| `publishing.toc_depth` | Deepest Markdown heading level included in linked article contents in HTML and branded PDFs, from 0 (off) to 6. Default is 2. |
| Article `cover_pdf` | Optional filename in `branding/`. The first page replaces the generated cover and sets the paper dimensions. Use a single-page, unrotated PDF with a zero-origin media box. |

The HTML view displays the collection artwork and an HTML title block. For standard articles, the web view and static HTML export generate section links from the Markdown headings. When generating contents, KB Forge suppresses recognized contents lists, including local link lists and entries that match document headings. To remove these lists from Markdown sources, open **Revision proposals → Preview contents cleanup**, review the proposed deletions, and apply the approved revisions. To see the cover and paginated contents, open the branded PDF from **Publish**. For PDF references, choose **Download → Original PDF** from the article or Publish screen. PDF interior pages use the collection logo and artwork with the document ID, revision, update date, and page number. The renderer shades blockquote text and keeps headings with the start of their content where space permits. Third-party renderers can use the same metadata and files.

### Workspace branding and fonts

In **Settings → Collection settings → Advanced settings → Workspace and publication appearance**, choose Letter or A4, select the standard or centered artwork PDF layout, and control the labels beside logos independently. Set `branding.show_name` to `false` to hide the collection name in the HTML article header when it has a logo. Set `workspace.show_name` to `false` to hide the workspace name beside the navigation logo. Both settings default to showing the name. The text label is displayed when no logo is configured.

The optional `workspace` object controls the KB Forge interface and the exported site's outer layout. Set `name`, an optional `logo` filename under `branding/`, and `accent`, `navigation`, and `background` as six-digit hex colors. Exported homepages and article navigation use the workspace name and logo when set, with the collection name and logo as defaults. The workspace derives text, focus, controls, surfaces, and table colors from the configured palette for light and dark backgrounds. The `branding` and `publishing` settings control the article itself. Previews, saved articles, published HTML, and branded PDFs derive their light-paper heading and table palette from the collection branding color. Explicit artwork remains as designed.

### Publication fonts

Place TrueType font files under the collection's `branding/` directory. The example collection includes optional, unmodified font files with their SIL Open Font License notices. To use the example fonts in your own collection, copy the chosen font and its notice from `example/branding/` to your collection’s `branding/` directory. Merge the relevant settings below into your existing `kbforge.yaml` and restart KB Forge.

- Inter Variable 4.1 upright and italic for document text. [License](../example/branding/Inter-OFL.txt)
- Noto Sans CJK SC 2.004 for Simplified Chinese coverage. This regional build is about 17 MiB. [Upstream](https://github.com/notofonts/noto-cjk/tree/Sans2.004) · [License](../example/branding/NotoSansCJK-OFL.txt)
- Source Code Pro 2.042 Regular for monospace text. [Upstream](https://github.com/adobe-fonts/source-code-pro/releases) · [License](../example/branding/SourceCodePro-OFL.txt)

Add the settings you need to `kbforge.yaml`. This example uses all three families:

```json
{
  "publishing": {
    "fonts": {
      "regular": "InterVariable.ttf",
      "italic": "InterVariable-Italic.ttf"
    },
    "font_fallbacks": {"zh-CN": "NotoSansSC-VF.ttf"},
    "code_font": "SourceCodePro-Regular.ttf",
    "font_weights": {
      "body": 400,
      "heading": 600,
      "caption": 400
    },
    "font_licenses": ["Inter-OFL.txt", "NotoSansCJK-OFL.txt", "SourceCodePro-OFL.txt"]
  }
}
```

- `fonts.regular` is required when defining a family. For static families, optionally provide separate `bold`, `italic`, and `bold_italic` filenames. For a variable family, the upright and italic files can supply their respective weights. An upright file with an `ital` or `slnt` axis can supply a slanted face when a separate italic file is absent.
- `font_weights` is optional. Defaults are 400 for body and captions, and 700 for headings. Each accepts an integer from 1 to 1000. Markdown strong emphasis requests at least 700, emphasis requests italic, and nested emphasis combines them. Variable faces use the requested weight within the supported `wght` range. PDFs pin other axes at their defaults, except `ital` and `slnt` when selecting style. Static PDF families choose the closest configured weight in the requested style, then use upright if no italic face is available.
- `font_fallbacks` maps a language tag or `default` to a filename or another family object. KB Forge tries the primary face first, then matching language fallbacks, the default, and other configured fallbacks. The PDF renderer can also try a system CJK font for missing Chinese glyphs. It then tries the bundled Noto Sans Symbols and Noto Sans Symbols 2, including for ☐, ☑, ☒, and ✓. If no font covers a character, the generated PDF shows a hollow square (□) and KB Forge logs the affected Unicode code points. The source Markdown retains the original characters. [Noto Sans Symbols license](../kbforge/resources/NotoSansSymbols-OFL.txt) · [Noto Sans Symbols 2 license](../kbforge/resources/NotoSansSymbols2-OFL.txt)
- `code_font` is optional and accepts a TrueType `.ttf` filename. Choose a monospace font for fenced PDF code and for inline and fenced code in HTML, including fences labeled `text`. HTML defaults to a system monospace font. PDF code defaults to Courier and uses the publication family or its fallbacks for additional glyphs.
- The interactive viewer and exported HTML use local TrueType `.ttf` files with CSS weight ranges. Exported sites include referenced font assets and license notices for offline use. PDFs use FontTools to instantiate variable TrueType faces in memory and embed the glyphs they use. TrueType-outline collections (`.ttc`, first face) are supported in PDF. CFF and CFF2 OpenType outlines are unsupported by this font pipeline.
- `publishing.font` remains supported as a single face. PDF precedence is `publishing.fonts`, then `publishing.font`, then the absolute path in `KBFORGE_PDF_FONT`, then the built-in fonts. The environment setting applies only to PDFs. Existing collections require no configuration migration.
- Theme bundles preserve referenced font files, notices, and settings. Confirm redistribution rights before sharing custom fonts and list any accompanying copyright or license files by filename in `font_licenses`. [Inter upstream releases](https://github.com/rsms/inter/releases) · [SIL Open Font License FAQ](https://openfontlicense.org/ofl-faq/)

### Custom PDF cover layout

Set `publishing.cover_layout` in `kbforge.yaml` to place elements on the generated cover. Each element has a bounding box. Set `x` and `y` as percentages from the left and top edges of the page and `width` and `height` as percentages of page size.

```json
"cover_layout": [
  {"image": "logo", "x": 72, "y": 8, "width": 18, "height": 7, "align": "right"},
  {"field": "title", "x": 10, "y": 21, "width": 80, "height": 18, "size": 28, "bold": true},
  {"image": "cover_image", "x": 10, "y": 43, "width": 80, "height": 35, "align": "center"},
  {"field": "updated_on", "x": 10, "y": 88, "width": 80, "height": 5, "size": 11}
]
```

- Use `image` with `logo`, `cover_image`, `header_image`, or `footer_image`. Images retain their proportions. Unconfigured images are skipped.
- Use `field` with `title`, `id`, `revision`, `updated_on`, `owner`, `author`, `status`, `language`, `organization`, or `cover_note`. The `revision` field displays a localized label such as **Revision 7**. Use `text` for literal text. Optional text settings are `size` in points (default 12), `bold` (default false), and a six-digit hex `color` (default `#202020`).
- Alignment is `left`, `center`, or `right`. Elements start at the top of their boxes and are drawn in list order. Export reports text that exceeds its box.

The built-in cover places the cover note below the title, artwork, and article details. A custom layout can position the note with a `cover_note` box. Without that box, KB Forge fits the layout above the note. If the article uses an imported cover or has the generated cover disabled, the note appears at the start of the body. The layout travels with a theme ZIP. Restart KB Forge after changing collection settings, then use **Open branded PDF** to preview the cover.

### Deliberate ID migration

Stop KB Forge and back up the collection before changing an assigned ID. From the checkout, preview the affected edition paths, then apply the migration explicitly:

```sh
python3 -m kbforge work-collection --renumber OLD-00001 NEW-00001
python3 -m kbforge work-collection --renumber OLD-00001 NEW-00001 --force
python3 -m kbforge work-collection --validate
```

The tool moves all editions and shared assets together, records the old ID in each edition's `previous_ids`, and keeps both IDs reserved. It updates `related` and conventional relative Markdown links between articles. Review custom metadata and external links separately and regenerate any exported PDFs or HTML.

For a collection-wide prefix or digit-width change, use the bulk preview and apply commands below. Replace `DOC` and `5` with the requested prefix and digit count. Use `py -3.13` in place of `python3` in Windows PowerShell.

```sh
python3 -m kbforge work-collection --renumber-all DOC 5
python3 -m kbforge work-collection --renumber-all DOC 5 --force
python3 -m kbforge work-collection --validate
```

The preview lists the old and new IDs. The command keeps each article's numeric value, including in drafts and retired editions. Applying the migration updates the numbering settings for new articles as well. The allocation start and separator are preserved by default. Pass `--separator=-` or `--separator=_` to set the separator explicitly.

A destination must be unique and unused, including among IDs reserved for deleted articles. If two articles have the same numeric suffix, an ID has no numeric suffix, or a number exceeds the requested width, resolve the issue before applying. Use the single-article command to assign a different numeric suffix where needed. Keep a record of the preview mapping with the backup.

## Article packages

The workspace **Import article** action previews a Markdown file, an article ZIP, or a KB Forge export. The CLI also accepts article directories. Standard YAML import requires the optional parser. Confirmed new imports use the next permanent ID and start at Draft, Revision 1. The portable `$next_number` placeholder represents the complete new ID. See the [maintenance guide](maintenance.md) for validation, duplicate handling, ID correction, trash, and backups.

An **article package** is a directory containing one article, including all its language editions and shared images. Its contents use the same layout as a directory under `articles/<id>/`:

```text
my-article/
  en-US.md
  zh-CN.md
  assets/
    input-selector.png
```

- Include at least one `<language>.md` file. Each edition must follow the article metadata rules above, name a language and document type configured in the destination collection, and carry the same valid `id`. The package directory name can differ from the ID. Include the source edition when supplying translations.
- `assets/` is optional. It can contain PNG, JPG, GIF, WebP, or SVG files up to 8 MiB each, following the collection's image naming rules. Use relative image references such as `assets/input-selector.png`. Keep only article editions and assets in the package. Symbolic links are unsupported. Any collection-wide branding must already be installed in the destination.
- The ID must be unused in the destination, including its reservation registry. To add another language edition to an existing article, manage it in that article's directory.

Stop KB Forge before importing. From the checkout, run:

```sh
python3 -m kbforge work-collection --import-package /path/to/my-article
```

KB Forge validates the incoming editions and their references against the destination, reports warnings, and registers the imported ID. Validation errors abort the import. The source package remains available for editing or reuse. The defaults for new article ID allocation do not affect the package's explicit ID.

## Collection-wide standards migrations

KB Forge provides named migrations for upgrading existing article files when a standard changes. Each migration defines its own rules for transforming the source files. Run `python3 -m kbforge --help` for the available migrations. Running a migration without `--force` lists affected editions without writing changes.

The `author` migration fills missing, null, or blank author fields with a name you supply. It preserves existing credits, article content, IDs, and revision dates. Use it on a collection whose uncredited articles share that author. Stop KB Forge and back up the collection before applying the migration.

```sh
python3 -m kbforge work-collection --migrate author --author "Example Author"
python3 -m kbforge work-collection --migrate author --author "Example Author" --force
```

Export HTML and PDFs again to reflect changes in published copies.

## Revision history and retention

KB Forge saves a portable copy of the complete article folder before tracked changes, including editor saves, controlled package updates, bulk edits, review records, and supported identifier and standards operations.

- `history/revisions/<id>/<timestamp>-<random>/article/` contains the preceding editions and assets. Its sibling `revision.json` records a UTC timestamp, change summary, and optional attribution.
- `history/imports/<id>/<timestamp>-<random>/` contains compatible pre-import snapshots. Older snapshots without a manifest use a generic label. History follows previous IDs retained at reassignment.
- History entries record operation type alongside the timestamp and note. Older entries remain readable.
- The internal `_kbforge_last_review` object stores an `at` date, an `outcome` of `unchanged`, `updated`, or `follow-up`, and optionally `by`. Recording a review also sets `review_on`, and preserves `revision` and `updated_on`.
- Restoring an edition restores Markdown, eligible metadata, and referenced images as a new revision. It retains the current ID, lifecycle and review information, other editions, and unused assets. The Markdown comparison is bounded. Inspect the archived source when reviewing a very large change.
- Collection ZIP backups include history and Trash. Article packages contain the current editions, front matter, and assets. Published releases and collaboration transfers omit snapshots and Trash. Full copies can increase disk and backup use, and history has no automatic expiration. Archive older history outside the collection after verifying a complete backup. Permanently deleting a Trash entry can leave copies in history, previous backups, or published sites. Review those locations separately and retain the ID reservation.

## Publication governance

Merge named destinations and optional policy settings into `kbforge.yaml`. Use a dedicated directory outside the collection. Relative paths start from the collection directory.

```json
{
  "publication_destinations": {"staff-guide": "../staff-guide-site"},
  "publication_policy": {
    "missing_review_dates": "warn",
    "overdue_reviews": "block",
    "outdated_translations": "warn"
  }
}
```

Each policy defaults to `warn`. Set it to `block` to require correction. Missing owners, invalid required metadata and translations, missing or invalid assets, broken links, links to unpublished editions, and required rendering failures block managed publication. Preflight checks published editions and reports unreadable source files whose lifecycle cannot be identified. Workspace publication and `--publish-site --apply` enforce these checks. Static exports and `--push-site` keep their existing workflows.

Rollback verifies the chosen release’s output files and switches the active publication pointer. Recover source content through revision history or collection backups. Back up the publication destination separately to retain release history.

Set `workspace.require_revision_note` to `true` to require a note when the editor saves a material change. Preview and unchanged saves can proceed without a note. Review completion dates may be historical and must be today or earlier.
