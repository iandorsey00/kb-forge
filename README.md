# KB Forge

English · [简体中文](README.zh-CN.md)

KB Forge is a toolkit for creating, organizing, validating, and publishing portable knowledge bases. Articles use Markdown with YAML front matter, and images and attachments are stored as ordinary files. The same collection should remain readable and maintainable with ordinary tools if an organization replaces KB Forge.

![KB Forge showing a branded troubleshooting article from the fictional Northshore Field Services example collection](docs/images/kb-forge-example.png)

## Documentation

English and Simplified Chinese (`zh-CN`) documentation are required for each release that changes a documented workflow. Both editions should be complete, easy to navigate, and linked to each other. Update both editions in the same change when behavior, configuration, or the standard changes.

The documentation should include:

- **Documentation standard.** A dedicated, versioned specification that explains the directory layout, metadata fields and allowed values, permanent IDs and organization-defined prefixes, asset naming and placement, relative links, article relationships, translations, regional applicability, and the article lifecycle. Identify required rules, configurable defaults, and examples. Include a complete article and its assets that readers can inspect in a Markdown editor.
- **Getting started and authoring.** Installation and setup, followed by a walkthrough of creating an article, adding an image, finding the article by text and metadata, fixing a validation finding, previewing the branded article, and exporting a PDF.
- **Configuration and maintenance.** Examples for configuring IDs, metadata, templates, validation, and branding. Explain review and translation updates, common validation failures, and how to use and maintain the collection with ordinary tools.

Keep commands, YAML keys, and identifiers consistent across editions. Translate the explanations, headings, captions, and other reader-facing text. Before release, follow the walkthrough in both languages, check example files and links, and verify that the Chinese sample renders legibly in HTML and PDF.

This requirement applies to KB Forge's own documentation and its demonstration. Organizations can choose which languages to support in their collections, and individual articles may have a single language edition.

## Get started

Install Python 3.11 or later and a current Pandoc with GFM `attributes` support (`pandoc --list-extensions=gfm`). Make sure both are available on your PATH. The workspace needs no cloud account or additional Python packages. The paginated PDF renderer uses optional dependencies.

From the repository root, make a working copy of the demo. The application writes changes to the collection you open.

```sh
cp -R example demo-work
python3 -m kbforge demo-work
```

In Windows PowerShell, use `Copy-Item -Recurse example demo-work` and `py -m kbforge demo-work`. Open [http://127.0.0.1:8765](http://127.0.0.1:8765). Stop the application with Ctrl+C. Use `--port 8766` if the default port is busy.

For Mermaid fences and SVGs in branded PDFs, install the optional [offline diagram renderer](docs/standard.md#install-offline-rendering-support). Use **Mermaid** in the editor for workflows and **Images** for SVG layouts or raster screenshots.

To read published articles from another computer, see [network access and shared deployments](docs/network.md).

To import a draft, open **Import article**, choose a Markdown file or ZIP, and review the proposal before confirming. From **Tools** on the home page, select the language and download the collection’s **authoring specification**. See [collection maintenance](docs/maintenance.md) for imports, trash, and recovery.

For Word documents and PDFs, open **Import article → Convert or resume a document batch**. The [DOCX migration guide](docs/docx-migration.md) and [PDF migration guide](docs/pdf-migration.md) cover local conversion, optional OCR, saved review, and per-file confirmation.

Use [spreadsheet import](docs/spreadsheet-import.md) to match an XLSX link column against local PDF folders or downloaded ZIPs, review editable figures, and create drafts.

Use the [inventory migration command](docs/inventory-migration.md) to convert a larger SQLite source inventory, approve drafts as a set, and record which article represents each original path.

Use the [local source catalog](docs/source-catalog.md) to search original documents, open their native files, and review optional article drafts.

To review Markdown edits across multiple articles, export from **Catalog** and upload the edited ZIP in **Revision proposals**. Review each article’s diffs and apply the approved set when ready. [Revision batch guide](docs/maintenance.md#review-a-markdown-revision-batch)

### Try the demo

1. Open **Create → New article**. Choose **Procedure**, keep **New article** as the source, enter a title and owner. Open **Additional details**, set a future review date, and enter a distinctive tag such as `demo-cable`. Select **Create draft**. On a fresh copy, the new ID is `FIELD-000005`.
2. Add text under **Purpose** and **Steps**. Use **Split** to see how the Markdown renders while you write. Place the cursor on the line after which you want the picture, choose a PNG, JPEG, or SVG in **Images**, describe it, and select **Insert images**. Then select **Save changes** to save the text and image reference together.
3. In **Catalog**, search for `demo-cable`. Open the article to check the branding and image. Use **Validation** to find problems. The supplied incomplete practice draft intentionally has a missing owner, a missing section and image, and an overdue review.
4. Select **Publish**, then **Open branded PDF** to preview it in a new tab or **Download PDF** to save it as `<id> <title>.pdf`. Install PDF support below if the buttons are unavailable. Try the Chinese edition of `FIELD-000001` to check the characters and screenshot.
5. In a text editor, open `demo-work/articles/FIELD-000005/en-US.md` and inspect its front matter and relative image link. Open the image in the article's `assets` folder directly.

Run repository validation without the browser with `python3 -m kbforge demo-work --validate`. Exit code 1 indicates errors. Run the automated tests with `python3 -m unittest discover -s tests`. For the browser tests, install `websocket-client` in the test environment, set `KBFORGE_CHROME` to the Chrome or Chromium executable, and run the same command.

Run `python3 -B tests/run_ci.py --output /path/to/new-test-results` to run the regression and automated acceptance checks and create a timestamped ZIP with both reports and the console log. Use a new folder outside the checkout. Add `--assisted` to open the graphical runner after automation. In **Results → Download report ZIP**, download an updated ZIP that includes the assisted review. Review local paths and attachments before sharing.

## Reference

See the [architecture and implementation priorities](docs/architecture.md) for design decisions, current limits, and the order of planned improvements.

Read the [KB Forge Documentation Standard](docs/standard.md) for file layout, metadata, lifecycle, translation and migration. The [demo collection](example/kbforge.yaml) shows the identifier format, article templates and organization branding.

Use [custom metadata fields](docs/standard.md#custom-metadata-fields) to add typed fields with optional defaults to the article editor.

The optional bilingual workspace [Intelligent Search](docs/intelligent-search.md) opens matching passages in the original rendered article and supports verified PDF page links.

By default, the workspace runs on loopback for one local operator per collection. An explicit [LAN workspace option](docs/network.md#full-workspace-on-a-lan) enables access on a selected address. The browser interface is in English. Use the paginated renderer below for PDF export. See the standard for local allocation, Markdown, and import limits.

### Publish a paginated branded PDF

On macOS, Windows, or Linux, install the optional dependencies into the Python environment used to run KB Forge:

```sh
python3 -m pip install -r requirements-pdf.txt
python3 -m kbforge demo-work --export-pdf FIELD-000002 en-US --output article.pdf
```

You can also use **Publish → Open branded PDF**. See the [publishing settings](docs/standard.md#branded-publishing) for cover art, page artwork, and Chinese fonts. Paginated export supports headings, paragraphs, lists, code blocks, local images, and Markdown pipe tables. Fenced blocks, including fences labeled `text`, preserve whitespace and use a shaded box with monospace lettering for ASCII text. Table cells use plain text, with alternative text in place of images. Print the published PDF from your PDF viewer when you need a paper copy or different printer settings.

### Move a theme to another collection

1. From the source KB Forge checkout, export the collection theme. Use a new ZIP filename.

   ```sh
   python3 -m kbforge my-collection --export-theme my-theme.zip
   ```

2. Copy the ZIP to the destination computer. In an up-to-date KB Forge checkout, use an existing collection or copy the included `example` directory to `work-collection`.
3. Stop KB Forge if it is serving the destination collection, then import the ZIP and start it again.

   ```sh
   python3 -m kbforge work-collection --import-theme my-theme.zip
   python3 -m kbforge work-collection
   ```

In Windows PowerShell, use `py` in place of `python3` and `Copy-Item -Recurse example work-collection` to copy the sample. Insert the actual path to the ZIP if it is stored elsewhere.

The ZIP contains the `workspace`, `branding`, and `publishing` settings and the assets those sections reference. Articles, numbering, templates, and article-specific PDF covers stay with their collections. Export the destination theme to a separate ZIP first if you want a backup of its settings. Import replaces the three theme sections and stops before updating them if an existing asset has the same name and different contents.

### Back up and restore collections

Save any edits and stop KB Forge before backing up. Run one of these commands from the app directory. Use a new ZIP filename and an existing destination folder outside the collections.

```sh
python3 -m kbforge ../collections/work-collection --backup-collection --output ../work-backup.zip
python3 -m kbforge ../collections --backup-all-collections --output ../collections-backup.zip
```

On Windows use `py` in place of `python3`. The second command finds collections directly under the given parent by their `kbforge.yaml`. Backups include the whole collection, including articles, IDs, configuration, branding, and local assets. The command verifies the ZIP and rejects symlinks and special files. Store a copy separately from the application and collection.

To restore, extract your ZIP into a new folder. Open the extracted collection by passing the folder that contains its `kbforge.yaml`, for example `python3 -m kbforge ../restored/work-collection`. Check a few articles and their images before switching to it. For a single recovered article, use [article package import](docs/standard.md#article-packages). An unused, unreserved ID ending in `00001` can be imported even if automatic allocation starts at 2.

### Update the app

Use **Settings → Updates → Check for stable updates** to review an available stable release, changes to dependency files or collection standards, and any local draft recovery warning. Save work on every connected device and finish active imports or backups. Select the confirmation checkbox, then **Install stable update**. The check runs in the background every 15 minutes and at startup.

The updater only installs a stable `vX.Y.Z` tag on the checkout’s configured upstream branch, using a Git fast-forward. Unreleased commits and release candidates require a separate checkout. If local files or commits block the update, inspect `git status --short` and keep your edits before retrying.

After installation, stop and relaunch KB Forge using the same collection path, port, bind options, and environment. Check `/health` at the original address before reloading the article. For v0.18.0, use the [Windows production upgrade and rollback guide](docs/upgrade-v0.18-windows.md).

If the app is stopped, run `python -m kbforge --update` from the Git checkout to apply a stable update. For an archive installation, extract the [new release](https://github.com/iandorsey00/kb-forge/releases) beside the old app folder and launch it against a verified collection backup or test copy before switching production.

### Manage local collections

Run `python -m kbforge` to reopen the last available local collection. On first use, or if that collection cannot open, KB Forge shows the collection manager. Use `python -m kbforge --collections` to go straight to the manager. From an open local workspace, use **Settings** to manage the collection, open another one, or back up and restore. Other collection tabs retain their own workspace. See the [collection manager guide and Phase 3 plan](docs/phase-3.md).

### Create a blank collection

Run this from the checkout with a new destination directory:

```sh
python3 -m kbforge work-collection --init --name "Support Knowledge Base" --prefix SUPPORT --digits 5
python3 -m kbforge work-collection
```

This creates a minimal configuration, an empty ID registry and article directory, and a generic article template. Use `--language` to set the first language (default `en-US`). Import a theme ZIP to add branding later. In Windows PowerShell, use `py` in place of `python3`.

### Rename a collection

Save your edits and stop KB Forge. Rename the collection folder, for example from `support-kb` to `support-kb-prerelease`, then open it with the new path:

```sh
python3 -m kbforge "/path/to/support-kb-prerelease"
```

Article IDs, internal links, and branding stay intact. Update any shortcuts, launch commands, or scheduled backup tasks that use the old path. If you also move the collection to a different parent directory, check relative backup and publishing paths in `kbforge.yaml`. Scheduled backups group archives by collection path, so the renamed collection starts a new backup series. Existing ZIPs remain restorable.

To change the workspace name shown in the app and exported site navigation, set `workspace.name` in `kbforge.yaml`, restart KB Forge, and regenerate the site. To change the organization label inside published articles, set `branding.name` and regenerate the outputs.

### Recover unsaved edits and review findings

The editor keeps recovery copies of changed Markdown and form fields in the current browser. Reopen the same edition using the same collection path, browser profile, and KB Forge address (including its port). Under **Recover unsaved edits**, choose a copy and select **Restore in editor**. If the saved edition or its fields have changed, use **Review draft contents** to copy the changes you want to keep. Only **Save changes** writes the Markdown article.

Recovery copies stored in the browser are separate from collection backups. Clearing site data can remove them. If the browser cannot store a copy, the form has expired, or a newer revision blocks saving, choose **Download recovery copy** before reloading or closing the tab. The text file contains the live Markdown and edited fields. Choose **Open latest editor in a new tab** to review the saved article and copy in the changes you want to keep. The download does not save the article.

In **Validation**, filter by severity and use **Edit article** to open a readable edition. Links and related-article references to retired material are flagged for review. Findings in files that cannot be opened in the editor show their collection-relative paths.

### Work with many images

Export the relevant pictures from the source presentation, or copy a screenshot to the clipboard. On the article edit page, select several files at once, drag them onto the editor or the **Images** panel, or paste a clipboard image into the editor. Check the alternative text for each. In **Images**, you can set an optional width such as `200px` or `60%`, then select **Insert images**. Under **Attached files**, select **Insert** to reuse an existing image below the cursor line, or **Copy Markdown** to place it manually. The references go below the current line in queue order. The files are stored immediately. Save the draft to keep the references.

Use **Write** for the full Markdown pane, **Split** to see the source and rendered content together, or **Preview** to see unsaved Markdown in the branded article layout using the saved article details. Switching views keeps your writing in the editor. Open **Markdown guide** in the editor for examples of headings, lists, links, images, tables, and Mermaid. The first changed save of a new draft is Revision 1. Later changes increment the revision. Preview and saves with no changes leave it alone. Article details, classification, and configured custom metadata are in collapsible panels. Press **Ctrl+S** on Windows or Linux, or **⌘S** on macOS, to save. **View article** opens the saved version in a new tab. Save errors appear in the editor so you can correct them without losing the draft. In **Catalog**, sort by title, article number, most recently updated, or next review date.

For images that belong to a list item, place the cursor on the line with its list marker. KB Forge picks up the indentation. To override it, set **Indentation for list images** to the number of characters before the item text, counting the marker. For example, use 3 spaces for `1. Step` and 2 for `- Step`. For an existing attachment, enter **Alternative text for reused image** and set **Image width**, then choose **Insert**. You can also adjust a width in Markdown with `{width=60%}`. See the [Markdown example](docs/standard.md#images-links-and-branding). Validation can identify unreferenced assets if you abandon a draft.

### Group articles in the catalog

Use **Group by** in the workspace catalog or published site. Group by category for general browsing, product for product support, article type to find procedures or references, and language, tag, region, or country for more specific collections. The workspace also supports owner, status, and review date. An edition appears in each of its assigned groups. Changing the grouping applies immediately and keeps the current search and filters. Your browser remembers the selection, including **None**, for that collection or published site. An explicit `group` URL parameter overrides the remembered choice for that visit. The catalog opens grouped by category by default. Configure another default and consolidate alternate names in [Catalog grouping and category aliases](docs/standard.md#catalog-grouping-and-category-aliases).

### Export Markdown packages

In the workspace, open an article and select **Publish → Download Markdown package** or **Download Markdown and PDFs**. Both include every language edition of that article. For one article or a ZIP of the whole collection's article packages, run:

```sh
python3 -m kbforge work-collection --export-package FIELD-000001 --output article.zip
python3 -m kbforge work-collection --export-packages --with-pdfs --output article-packages.zip
```

The ZIP preserves the Markdown front matter and article images under `markdown/<id>/`. Combined exports add branded PDFs under `pdf/<id>/` and need the optional PDF dependencies. Use **Import article** to inspect the ZIP directly or extract `markdown/<id>/` and pass it to `--import-article`. Copy any article-specific covers from the ZIP's `branding/` to the destination collection's branding directory. Use the bulk export to preserve links between article folders and a separate [theme export](#move-a-theme-to-another-collection) to transfer collection-wide branding. The bulk export includes drafts and retired editions. Share the ZIP with the same care you would use for a source collection. If any edition has a missing image or another PDF rendering error, the combined export stops and removes the incomplete ZIP. Fix the reported problem and rerun the command.

### Export published PDFs to a folder

```sh
python3 -m kbforge work-collection --export-pdfs --output published-pdfs
```

Install the PDF dependencies above and choose a new output folder. The command generates one branded PDF per published language edition. Drafts and retired articles are excluded. Files are named `<id> <title>.pdf`, or `<id> [<language>] <title>.pdf` when multiple editions of the same article are exported. You can share the finished folder through OneDrive or upload the PDFs to a SharePoint document library.

### Export a static site

```sh
python3 -m kbforge work-collection --export-site --output published-site
```

Install the PDF dependencies above and use a new output directory. The output includes an index, a shared stylesheet, a `manifest.json` listing edition IDs, languages, revisions, and relative output paths, and a branded HTML page and PDF for each published language edition. Each edition's files sit side by side at `articles/<id>/<language>.html` and `articles/<id>/<language>.pdf`, relative to the output directory. The homepage is `index.html` at the root, and both it and each article page offer a PDF download named `<id> <title>.pdf`. The homepage searches published article text, titles, IDs, and tags with no server or network connection. In the KB Forge workspace, use the navigation search box or the catalog to search article text and metadata, including drafts. Images are embedded in the HTML, and site links are relative. Open `index.html` locally or copy the entire output directory to a static web host.

If PDF generation fails, the export reports the article ID and language and removes the incomplete output. Chinese PDFs require a font with the needed glyphs. Use `--export-site --html-only` to omit PDFs and their links. HTML-only exports need FontTools when using custom web fonts, and can run without ReportLab or pypdf.

### Published documentation API

Add `--include-api` when exporting or publishing a site to make its published editions available as JSON. See the [API guide](docs/api.md) for the Windows smoke test, endpoint and field reference, access policy, structured citations, offline Lumen 7 example and incremental ingest workflow. Run `python -m kbforge COLLECTION --knowledge-report` to review published text coverage and advisories locally.

Try [local Chat](docs/chat.md) for cited answers, passage search and restricted draft review. Chat is disabled by default.

### Publish and roll back a site

Add named filesystem destinations to the collection's `kbforge.yaml`:

```json
"publication_destinations": {
  "preview": "../preview-site",
  "team": "/path/to/mounted-share/team-site"
}
```

Use an absolute path or one relative to the collection directory. Each destination needs its own empty folder or a new folder under an existing parent. A local folder, mounted network share, or locally synced folder works through the same interface. Keep the destinations separate from the collection source.

```sh
python3 -m kbforge work-collection --publish-site preview
python3 -m kbforge work-collection --publish-site preview --apply
python3 -m kbforge work-collection --rollback-site preview
python3 -m kbforge work-collection --rollback-site preview --apply
python3 -m kbforge work-collection --copy-site preview --output offline-site
```

Preview compares published editions with the destination's current release. Apply builds a complete snapshot in `releases/<release-id>/` and then switches the destination's root `index.html` to it. Share the root homepage as the stable entry point. The release homepage's **What’s new** section lists up to ten recently published or updated editions. Add an optional `release_note` string to an edition's front matter for a reader-facing summary. Rollback chooses the active release's predecessor by default, or you can specify `--release ID`. A rollback changes the active site without changing the source collection. Old release URLs remain readable wherever the destination is served, so use host access controls and remove any retained snapshot that must be withdrawn.

`--copy-site` copies the current published snapshot for offline reading. A named destination receives one-way publishes from its source collection. For synced folders, visibility on other machines depends on the sync tool.

### Collaborate on an editable site

Use one dedicated folder accessible to all editors, such as a mounted network share with normal file locking and atomic rename support. The folder contains `site/` for readers and `source/` for editors. Serve only `site/` and give editors access to the collaboration folder. Source snapshots include drafts, the ID registry, and branding. Each editor configures their own backup and named publishing paths.

The first publisher creates the shared site from their existing collection:

```sh
python3 -m kbforge work-collection --push-site /path/to/team-kb --apply
```

Another editor clones it into a fresh local directory and opens the clone in KB Forge:

```sh
python3 -m kbforge --clone-site /path/to/team-kb --output my-editable-kb
python3 -m kbforge my-editable-kb
```

After saving edits, preview and apply the merge. Set an article's status to `published` to include it on the reader site. Add `--html-only` when pushing if the reader site only needs HTML.

```sh
python3 -m kbforge my-editable-kb --push-site /path/to/team-kb
python3 -m kbforge my-editable-kb --push-site /path/to/team-kb --apply
```

Changes to different files merge automatically. When two editors independently allocate the same new ID, KB Forge keeps the shared ID, moves the incoming article to the next free ID, and updates its editions, conventional relative Markdown links, and `related` references. Preview shows the proposed mapping. Both editors changing the same existing file differently stops the push and lists the conflicting paths. Clone the latest shared version into a fresh directory, reconcile those files there, and carry over the rest of your edits before pushing. A successful push also tells you to clone again if other editors' changes or ID reassignment made the shared snapshot differ from your working copy. Your local article files are preserved.

### Distribute a site through OneDrive or SharePoint

| What readers or editors need | What to share |
| --- | --- |
| A browsable site in a web browser | Deploy the full export to an approved static web host. Link to its homepage from SharePoint. |
| PDFs they can open from the document library | Upload the published PDFs to a SharePoint library or a shared OneDrive folder. |
| The complete site for offline reading | Share the complete export folder or a ZIP of it. Readers sync or extract the whole folder and open the local `index.html`. |
| An editable collection | Share the collaboration folder with editors only. They sync the folder and clone from its local path. |

**OneDrive.** Upload or copy the exported folder into OneDrive and share it with the intended readers. Keep its folder structure intact so the article, stylesheet, and PDF links work after download. For an editable clone, the shared folder must be the collaboration root containing both `site/` and `source/`. An eligible internal recipient can use **Add shortcut to My files** and the OneDrive sync app to get a folder in Finder or File Explorer. Wait until the release has synced and its files are available locally, then run the command below. Use the recipient's actual filesystem path. [Microsoft's OneDrive shared-folder guide](https://support.microsoft.com/en-us/onedrive/add-shortcuts-to-shared-folders-in-onedrive)

```sh
python3 -m kbforge --clone-site "/path/to/OneDrive/team-kb" --output my-editable-kb
```

**SharePoint Online.** Open the document library and choose **Upload** to add the PDFs, export folder, or ZIP. For offline reading or cloning from an editors-only library, use **Add shortcut to OneDrive** or **Sync** where available, then work from the resulting local path. SharePoint Online's default file handling may download or preview HTML as content. Use a static host for an interactive site with working navigation and CSS. [Upload to a library](https://support.microsoft.com/en-us/sharepoint/documents-and-library/upload-files-and-folders-to-a-library) · [Sync a library](https://support.microsoft.com/en-us/onedrive/sync/sharepoint-training/sync-sharepoint-files-and-folders) · [SharePoint HTML file handling](https://learn.microsoft.com/en-us/sharepoint/dev/solution-guidance/security-permissivesetting)

Use **one designated publisher on one machine** for destinations reached through OneDrive sync, including synced SharePoint libraries. Sync uses local copies, so KB Forge's push lock cannot coordinate concurrent pushes across machines. For multiple publishers, use a mounted share where all editors operate on the same filesystem with atomic directory creation and rename. Keep the collaboration root and `source/` restricted to editors. When readers need access, share the exported folder, PDFs, or `site/` separately.

### Schedule collection backups

Add a schedule to `kbforge.yaml`. This example backs up the collection every 24 hours to a sibling directory. Use an existing parent folder.

```json
"scheduled_backup": {
  "directory": "../collection-backups",
  "interval_hours": 24
}
```

While KB Forge is running, it checks at startup and once a minute. It creates a verified ZIP on the first run, then another when the configured number of hours has passed since the last archive. Each ZIP is retained. To check the schedule while the app is closed, follow the [Windows Task Scheduler, macOS launchd, or Linux cron setup](docs/scheduled-backups.md). The scheduler runs this command from the KB Forge checkout.

```sh
python3 -m kbforge work-collection --run-scheduled-backup
```

Run one workspace process per collection so its scheduler can wait for active edits to finish. Use the [separate reader](docs/network.md) to share published articles.

### Manage fonts, identifiers, and releases

Use a [static or variable font family](docs/standard.md#publication-fonts) for consistent typography in the article viewer, exported sites, and PDFs. The example includes Inter Variable, Noto Sans CJK SC for Simplified Chinese, and Source Code Pro for code, with their SIL Open Font License notices. To use a bundled example font in another collection, copy its file and license notice into that collection’s `branding/` folder and merge the relevant `publishing` settings from the standard into `kbforge.yaml`. The included Noto Sans Symbols 2 is an automatic PDF fallback and requires no collection settings. Install the publishing dependencies above to enable font inspection and PDF embedding. Re-export from Markdown after changing fonts to recalculate pagination. An imported PDF cover keeps its original typography.

Keep existing IDs as ownership changes. Switch the prefix for new articles when an official numbering scheme is adopted. For existing articles, [preview a collection-wide prefix or digit-width change](docs/standard.md#deliberate-id-migration) with `--renumber-all PREFIX DIGITS`. Keep the old-to-new map with your backup. Update references and regenerate the affected exports.

App releases use Git tags such as `v0.1.0` with a [changelog](CHANGELOG.md). Collection format and article revisions are independent of app releases. The in-app updater installs stable tags reachable from the configured Git upstream branch.

For reviewed batch transfers and original-first document presentation, see the [migration operator guide](docs/reviewed-transfer.md).
