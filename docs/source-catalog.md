# Search original source documents

The **Sources** catalog is a local workspace view for filenames, document titles, and extracted text. A source becomes searchable when it is indexed. Linking an article or creating a draft is optional. Verified byte-identical copies share a record and keep their individual original paths. Different originals remain distinct even when they produce the same text.

The index reads the SQLite inventory and its `inventory` and `verified_duplicates` views. It keeps its database, extracted text, draft proposals, and article links in the current user’s KB Forge application data outside the collection. Originals stay in their source folders. Source pages are available on the loopback workspace only. The catalog stays private when exporting the collection, public site, or published API.

## Index a disposable collection on Windows

Run KB Forge as the Windows user who can read the inventory and both source folders. Keep the earlier migration collection and job intact. Install Pandoc and the [local PDF tools](pdf-migration.md), including the packages in `requirements-pdf.txt` for graphics checks. Install Tesseract and its language data for OCR.

Identify the three inventory file IDs locally. Start with the engineering diagram, the Word document with formatting problems, and the normal text document. Use the exact source roots configured in the inventory. The command defaults to `%LOCALAPPDATA%\KBForge\SourceInventory.sqlite`.

```powershell
& {
    $Pilot = Join-Path $env:LOCALAPPDATA 'KBForge\SourceSearchPilot'
    $RootA = Read-Host 'First configured inventory source root'
    $RootB = Read-Host 'Second configured inventory source root'
    $Diagram = Read-Host 'Diagram file ID'
    $Word = Read-Host 'Complex Word file ID'
    $Text = Read-Host 'Normal text file ID'
    if (-not (Test-Path -LiteralPath $Pilot)) {
        python -m kbforge $Pilot --init
        if ($LASTEXITCODE -ne 0) { return }
    }
    python -m kbforge source-catalog $Pilot index --source-root $RootA --source-root $RootB --file-id $Diagram --file-id $Word --file-id $Text
    if ($LASTEXITCODE -ne 0) { return }
    python -m kbforge $Pilot --port 8876
}
```

Open the loopback address printed by KB Forge and choose **Sources**. Search for each file by name, then search for a phrase from the normal document. Open the diagram’s original PDF or a rendered page, and check its shapes, arrows, and labels. Open the Word original in Word and compare its tables, layout, and embedded content with the extraction and its notes.

In each result, confirm the **Original locations** list includes the expected source paths. Compare `Get-FileHash -LiteralPath $Path` on the originals before and after indexing. The hashes should match. Keep those checks and the original migration job local.

## Read the results

- **Full text** means the supported text extraction completed without known text gaps. Graphic and layout fidelity are reviewed separately.
- **Partial text** means text is searchable with limits such as missing pages, uncertain text, or OCR.
- **Metadata only** means there is no indexed body. Typical cases include legacy Word formats, oversized files, unavailable originals, and scans without recoverable text. Their filenames and available titles are still searchable.

Use **Open original** from a result or any available location on its details page. The PDF opens in its original format. Word originals download with their original extension so you can open them in Word. **Preview PDF page** renders the original page through Poppler, subject to the 16 MiB per-file limit. The source details show extracted text and conversion warnings separately. If a source changes or cannot be read, update the inventory and rerun the index before using the saved record.

Use **Link existing article** to associate an article ID and language edition without modifying either document. **Review a new draft** opens an editable Markdown proposal where available. Check the original and acknowledge fidelity warnings when the preview flags graphics, Word layout, or uncertain text. Applying the proposal creates a draft. Publishing remains a separate article action.

After the three-file pilot passes, run the same `index` command with both source roots and without any `--file-id` options. Add `--ocr-language eng` or `--ocr-language chi_sim` if the scans need OCR. Run the same command after an interruption to resume. Use `--retry` to retry sources with text or fidelity warnings after installing a tool or language pack. Use the same OCR option when rerunning an index.

The index command prints record and original-path totals, text coverage, pending entries, and counts of unavailable locations and sources. It reports fresh scan additions, removals, and updated locations separately. Compare those totals with the inventory reconciliation target and explain any scan changes separately. A `--file-id` run narrows the active view to the selected groups. A full run restores the full inventory view. Use `python -m kbforge source-catalog COLLECTION status` to read the latest coverage totals.

## Refresh original locations and publish nearby copies

Refresh the SQLite inventory for all configured roots, refresh its verified duplicate checks, and run the full `source-catalog COLLECTION index` command with the same roots and OCR setting. When a completed scan confirms that an indexed original is missing and exactly one newly available location contains the same bytes, KB Forge keeps the source ID, profile, and article links. **Original locations** shows the current path and **Former locations** shows the previous path. The index reports `moved_paths` and `move_matches_needing_review`. An ambiguous match or a document with changed bytes needs manual review. A newly indexed original needs a verified fingerprint before future scans can recognize it after a move.

To provide a PDF for an existing folder-based workflow, publish the reviewed language edition in KB Forge and preview the export. Choose the source profile explicitly and optionally repeat `--article-id` to limit the batch.

```text
python -m kbforge source-catalog COLLECTION publish-beside --profile Article
python -m kbforge source-catalog COLLECTION publish-beside --profile Article --apply
```

Review the original and destination paths and type `PUBLISH` at the confirmation prompt. KB Forge writes a separate PDF for each published edition beside its available linked originals. Each name includes the article ID, language, and revision. Existing files keep their contents. Rerunning the batch skips previously saved copies and reports occupied destinations. A future scan recognizes unchanged PDFs produced by this collection and keeps them out of its source catalog. Keep engineering drawing PDFs as original files in Sources. Folder publication reports the local writes. Verify any cloud sync through the sync client.

## Configure source profiles

Open **Settings → Manage source profiles** or **Sources → Source profiles** in the local workspace. Give each profile a stable key and a display label. Use the key for durable references such as CSV files. Changing the label preserves assignments.

Choose **Extracted text**, **Original document**, or **Rendered page preview** as the preferred view from search results. Sources without a renderable PDF can open their original from a preview profile. **Source details** remains available for original paths, extracted text, and article links. An optional article template is preselected when you review a new draft.

Filter **Sources** by profile, folder, file format, or indexing status. A folder filter includes its subfolders. Select individual sources on the current page or choose **All matching sources**. Use **Preview assignment** to see each current and proposed assignment before applying it.

**Unassigned** is the default for sources without a profile. **Excluded** keeps the assigned profile and original paths for review and hides the record from ordinary search and draft creation. Choose **Excluded** in the profile filter to review these records. Use **Restore from exclusion** to return them to search with their earlier assignments.

### Preview CSV assignments

Choose a local UTF-8 CSV under **Source profiles**, or paste its contents. Use one row per source. Include a `profile` column and either `record_id` or `original_path`. If the header includes both source columns, fill in exactly one per row.

```csv
record_id,profile
17,fictional-guide
28,Excluded
```

The profile column accepts a stable key, the current display label, or a review state. Original paths must match saved inventory locations. Two paths for a verified duplicate can refer to the same source. The preview flags unknown labels, unmatched records, and contradictory rows. Correct those errors before applying. Changes to an existing assignment or exclusion require acknowledgment in the preview.

Profile definitions, assignments, and pending previews stay in the collection’s private local source index.
