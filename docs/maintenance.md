# Maintain a KB Forge collection

## Manage collections and backups

In a local workspace, open **Collections** to switch collections, preview settings, verify a backup, or restore to a new folder. Keep old browser tabs open to finish work in the original collection. The optional supervised launcher adds verified application restart and recovery on updates with compatible dependencies. See the [collection management and update guide](phase-3.md#milestone-a--collection-management-and-operations).

## Inspect and import an article

Open **Import article** in the workspace. Choose a standalone Markdown file, a ZIP of one article directory, or a KB Forge export ZIP. In a multi-article export, select one article per confirmation. To bring back a whole collection with cross-article links, restore its collection backup instead.

Open **Tools** on the workspace home page, choose an authoring-specification language, and select **Download specification** to share the current templates, metadata fields, and a fictional example with an author. English and Simplified Chinese downloads are available. The specification uses collection rules and omits article contents, unrelated settings, and custom field default values.

Install the optional YAML parser in the Python environment used by KB Forge if you receive standard YAML front matter. JSON front matter and Markdown with no front matter work without the parser.

```sh
python -m pip install -r requirements-import.txt
```

Use **Refresh preview** after you select an import mode or edit the title, owner, language, template, Markdown, or additional JSON metadata. Review the findings and rendered article before confirming. Changing or cancelling a preview leaves the collection and ID registry alone. The workspace holds up to three previews in memory for 30 minutes. Re-upload a source after a restart or an expired preview.

- **Import as new** proposes the next complete ID and saves each edition as Draft, Revision 1. Use `$next_number` in source metadata or omit the ID.
- **Preserve existing ID** is for transfers and restoration. It retains supplied revisions and lifecycle status and requires a concrete, unused ID. Use Trash to restore an already reserved article. A published edition imported in this mode can appear in a subsequent publication.
- **Update an existing article** keeps its ID, publication status, other language editions, and assets. A material change advances the affected edition’s revision. KB Forge saves the previous article folder under `history/imports/<ID>/` before replacing it. If a replacement asset is shared with an edition outside the import, use a new asset filename or include that edition.

A matching ID, previous source fingerprint, exact Markdown and image match, or similar title or body is shown for review. Update an existing article, cancel, or explicitly confirm a separate copy. Imported files may reference local images and other editions through relative paths. Fix blocking errors before confirming. Missing optional Mermaid rendering is a warning. Bad packages, unsupported archive files, and unsafe paths are rejected.

The same workflow is available in the CLI. A directory is also a valid source. Use `--import-source ID` to pick an article from a multi-article export and `--preserve-import-id` or `--update-import-id ID` to select other modes. `--import-separately` confirms a separate copy when duplicate findings are present.

```sh
python -m kbforge work-collection --import-article counter.zip
python -m kbforge work-collection --import-article counter.zip --apply
python -m kbforge work-collection --authoring-spec --spec-language en-US
```

The legacy `--import-package` command still preserves the source ID. Pass `--import-separately` only after reviewing duplicate findings.

## Retire, trash, and recover

Open an article and expand **Manage article**. Retire obsolete knowledge to preserve its references and history. Move an article to Trash to remove all of its editions and assets from the active collection. Review its editions, assets, incoming references, and detected managed publications before confirming.

Trashing leaves incoming links and related-article references in other articles in place. Fix or replace broken references before republishing. Already published copies, downloaded PDFs, and previously exported sites are separate from the source collection. Republish managed destinations or replace distributed exports to remove or update those copies.

Open **Trash** from the workspace home page to restore an article or permanently delete its trashed files. Confirm permanent deletion only after checking any backups you need to retain. The ID remains reserved. **Assign next article ID** previews the new ID and files whose internal links or related IDs will change. Applying the change retains the original reservation and preserves edition revisions and assets.

Collection backups include Trash, import snapshots, and reservations. Restore a backup into a new directory and open that copy to verify the articles, assets, and Trash before switching collections. If workspace revision history is unavailable, an import update can be recovered by stopping the workspace, backing up the collection, and moving the active article folder outside the collection. Copy the snapshot’s Markdown editions and assets into the original article location. Keep the displaced folder until you have verified the recovery. Exported article ZIPs contain portable editions and their assets without trash, import snapshots, or the collection registry.

## Check diagram readiness

Open **Diagram diagnostics** from the workspace home page or run `python -m kbforge --diagram-status`. Run the offline check to verify Mermaid, SVG rasterization, and PDF library availability. Check the [offline rendering setup](standard.md#install-offline-rendering-support) for Node.js, Chrome or Chromium, and the pinned diagram packages.

Create the displayed local `diagrams.json` file to persist paths for a particular machine or service account. Use absolute paths and restart KB Forge after changes. The configuration is outside the collection and stays out of its backups. Environment overrides take precedence.

```json
{
  "dependencies": "/path/to/local/diagram-packages",
  "node": "/path/to/node",
  "chrome": "/path/to/chrome"
}
```

Use `KBFORGE_DIAGRAM_CONFIG` to select another local configuration file. Use `KBFORGE_DIAGRAM_DEPS`, `KBFORGE_NODE`, or `KBFORGE_CHROME` to override individual values.

## Review collection health

On the workspace home page, open a **Maintenance** count to filter the catalog for overdue reviews, missing dates, reviews due within 30, 60, or 90 days, outdated translations, or missing required metadata. The three date windows include today and are cumulative. Language and maintenance totals count editions. Lifecycle and owner totals count distinct article IDs within each group. Validation totals open the matching severity view. The homepage also shows the latest recorded KB Forge backup and successful publication across configured destinations.

Filter by **Owner** and **Maintenance**, open an edition, and choose **Manage article → Record review**. Record whether changes were unnecessary, completed, or still needed, and set the next review date. Save substantive changes in the editor first. A review record preserves the content revision. After a source edit, open **Outdated translations** and update **Source revision used** in each reconciled translation.

## Compare and recover revisions

Choose **Manage article → Revision history** on a saved edition to compare its old Markdown, metadata, and assets. Open **Revision details** in the editor sidebar to enter an optional note and attribution. Then select **Save changes**. Restoring an edition saves the current version and assigns a new revision to the restored content. Other editions, the current lifecycle status, and the review record stay in place. If an image from history would overwrite a file another edition uses, copy it to a new filename and update the reference in the editor.

Restore a collection backup into a new directory. Open the restored copy and verify **Validation**, **Revision history**, **Trash**, and representative articles, translations, and images before replacing the working collection. Back up the collection before external edits and keep complete copies of managed publication destinations separately.

## Edit metadata in bulk

Select up to 40 language editions in **Catalog** and choose **Edit selected metadata**. Select a field and preview the current and proposed values. Lists allow **Add**, **Remove**, and **Replace**. Single fields use **Replace**. Category aliases match their canonical categories. Use YYYY-MM-DD for dates, true or false for Boolean fields, and whole numbers for integers. Leave a replacement blank to clear an optional field. Confirm the displayed scope, and use **Refresh preview** on the conflict screen if a selected article changed. The proposed operation and selection carry over. Search and catalog settings are per browser and collection. Use **Reset filters and view** to clear them.

## Review a Markdown revision batch

1. In **Catalog**, select language editions and choose **Export selected Markdown**. To include the whole collection, open **Revision proposals** and choose **Export all editions**. The full export includes drafts and retired editions.
2. Work in a private copy of the ZIP. Edit only the Markdown bodies. Keep the original manifest, edition paths, and front matter. Keep `manifest.json` and its `markdown/` folder together when you create the ZIP. You can select both or compress their enclosing folder. You can omit unchanged Markdown files. The ZIP contains Markdown source, and image and attachment files stay in the collection.
3. Open **Revision proposals**, select the saved export, and upload the edited ZIP. Review each article's Markdown diffs and validation findings. Approving an article includes every changed edition shown for that article. Decisions are saved in the collection so you can leave the screen or restart KB Forge and resume later.
4. Choose **Apply approved revisions**. If an approved article changed since export or a proposed edit fails validation, the approved set remains unapplied. Open the blocked proposal and choose **Reject article** or **Mark as pending review** to proceed with the other approvals. Export a fresh batch to propose changes against the current article. Source and translation revisions follow the normal edition rules.

Applied changes appear in **Revision history**. Use the **Publication manager** when you are ready to publish. Saved batches contain source and proposed Markdown and are included in collection backups. **Delete saved batch** removes the saved review copy. Applied revisions remain in the collection.

For larger collections, split the export into batches of up to 4,096 language editions. Each Markdown file can be up to 512 KiB. ZIPs are limited to 16 MiB compressed and 48 MiB expanded.

To rehearse on fictional articles, open the [acceptance runner](#acceptance-runner-for-maintainers) in combined mode. It runs the automated proposal checks and offers two assisted tasks for reviewing a batch and resolving a conflict.

## Publish and roll back releases

Choose **Tools → Publication manager**, a configured destination, and any optional branded PDFs or published JSON API. HTML and search are included. Use **Run publication preflight** to review edition and translation changes and verify the selected artifacts can build. Correct blocking issues, review warnings, then confirm **Publish release**. If the build fails, the previous release stays active. Run preflight again after edits.

Select a previous release and preview its rollback before confirmation. Rollback changes the site readers see while preserving source files, revisions, and Trash. To change the source, restore an edition or collection backup and publish a new release. See the [publication settings](standard.md#publication-governance).

Installing a stable app update requires restarting KB Forge with its existing launch command or service manager. For Windows, see the [production upgrade and rollback guide](upgrade-v0.17-windows.md).

### Recover an interrupted article update

Bulk edits and revision restoration stage all replacements and keep original files until the write completes. If a write fails, KB Forge rolls it back. If the process stops mid-write or the filesystem also rejects rollback, KB Forge retains the recovery files and blocks workspace access, publication and backups until recovery. Keep `registry/.article-recovery` intact.

1. Stop every KB Forge process that uses the collection. If a forced exit left `registry/allocate.lock`, move that stale lock outside the collection only after confirming every writer has stopped.
2. Run `python -m kbforge /path/to/collection --recover-article-update` from the checkout used to run the workspace. On Windows, use the same Python interpreter that launched it.
3. Reopen the collection and check the affected editions. If recovery reports that an original is damaged or that a file was edited outside KB Forge, keep the recovery directory and consult the previous snapshots or a verified backup in a separate directory.

A managed release is built and verified in staging before the active pointer is replaced. A failed build or activation leaves the previous release serving. Publication rollback switches a verified destination and preserves the source collection.

Use **Browse** for article discovery, **Table** for selectable metadata columns, and **Maintenance** for review deadlines, findings, and translation status. The Publication manager remembers output choices per destination. Preview rollback from a previous release’s row.

## Acceptance runner for maintainers

From the checkout you want to verify, run `python -B tests/run_acceptance.py --mode both --gui --output ../kbforge-acceptance`. Use a fresh output directory for each version and the same directory when resuming. The optional graphical tool and terminal runner share test cases, synthetic fixtures, and evidence export. The tool stays outside the production workspace. The [RC4 guide](acceptance-v0.17-rc4.md#two-assisted-checks) describes the graphical controls and the two targeted Phase 2 checks.
