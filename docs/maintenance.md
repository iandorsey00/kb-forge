# Maintain a KB Forge collection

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

Collection backups include Trash, import snapshots, and reservations. Restore a backup into a new directory and open that copy to verify the articles, assets, and Trash before switching collections. An incident involving an import update can be recovered by stopping the workspace, backing up the collection, and moving the active article folder outside the collection. Copy the complete pre-update snapshot into that article's original location. Keep the displaced folder until you have verified the recovery. Exported article ZIPs contain portable editions and their assets without trash, import snapshots, or the collection registry.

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
