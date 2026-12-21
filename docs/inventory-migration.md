# Migrate a source inventory into drafts

Run the command locally on the machine that has the inventory and can read its source folders. On Windows, the default input is `%LOCALAPPDATA%\KBForge\SourceInventory.sqlite`. The database must expose the `inventory` and `verified_duplicates` views. KB Forge reads the database without modifying it.

Use a disposable collection for the first run. Confirm that OneDrive files are available locally and that the collection has a language and document type appropriate for the pilot. Install Pandoc and the [PDF conversion tools](pdf-migration.md). Install Tesseract with the appropriate language data if the PDFs need OCR.

## Plan and convert

Run from the KB Forge checkout using the Python environment that runs KB Forge. This example uses a fictional owner and the default `article` template in a blank collection.

```powershell
& {
    $PilotCollection = Join-Path $env:LOCALAPPDATA 'KBForge\MigrationPilot'
    python -m kbforge $PilotCollection --init
    if ($LASTEXITCODE -ne 0) { return }
    python -m kbforge inventory-migration $PilotCollection plan --owner 'Pilot reviewer' --language en-US --type article
    if ($LASTEXITCODE -ne 0) { return }
    python -m kbforge inventory-migration $PilotCollection convert
}
```

Use `plan --inventory PATH` for an inventory at another location. The plan prints the private job directory and records every original location. Verified byte-for-byte copies share one entry. Planning checks size and modification time against the inventory and compares verified duplicate hashes where available. It also saves hashes for the later conversion and apply checks. Missing, changed, unverified, unreadable, empty, oversized, and unsupported sources appear in the plan. DOCX and PDF inputs can be up to 16 MiB each. Review DOC and DOCM files separately.

Conversion is sequential and saves each completed result. Run `convert` again to resume queued work after an interruption. Use `convert --retry ENTRY` to retry a failed conversion after resolving the problem. For scanned PDFs, choose `convert --ocr-language eng` or `convert --ocr-language chi_sim`. That setting is reused on resume. Use `--ocr-language off` to turn OCR off.

## Review and apply

The commands below use the prefix `python -m kbforge inventory-migration COLLECTION` and run against the same job as the plan.

| Action | What it does |
| --- | --- |
| `status` | Lists entry numbers, source issues, conversion status, and review decisions. |
| `approve --clean` | Selects validated conversions with no outstanding content warnings or possible article matches. |
| `review ENTRY` | Shows Markdown, original paths, validation findings, and possible matches. |
| `review ENTRY --output FILE` | Saves a preview to a new Markdown file outside the collection. |
| `review ENTRY --markdown FILE` | Loads corrected Markdown and returns the proposal to pending review. |
| `approve ENTRY` | Approves an individual proposal. Add `--acknowledge-warnings` after checking flagged content such as OCR or omitted PDF images. Use `--separate` if a possible match should become a distinct draft. |
| `skip ENTRY` | Excludes an entry from apply. |
| `apply` | Checks the approved set against the saved source files, proposal content, collection settings, and duplicate findings before creating drafts. |
| `mappings` | Prints JSON with each original path, review status, and the resulting article ID and language when available. |

A failed preflight lists the affected entries and leaves the approvals saved. Review and approve the affected entries again if the collection findings changed. If the source bytes changed, exclude that entry and plan a new job from a refreshed inventory. To start a separate job, specify `--job DIRECTORY` between `COLLECTION` and the action, and use that option on every command for the job.

Apply creates drafts one at a time through the normal KB Forge import. Checks run again for each draft, so a match introduced by an earlier draft can pause the remaining apply. A draft already saved stays in the collection. Run `apply` again after an interruption to recover completed confirmations and continue without creating those drafts twice.

Keep the job directory with the migration records. It contains private paths, proposed Markdown, and recovery records. The SQLite file `job.sqlite` also provides the `migration_results` view. For example, `SELECT original_path, article_id, language FROM migration_results WHERE article_id IS NOT NULL` returns one result for each original location represented by a created draft.
