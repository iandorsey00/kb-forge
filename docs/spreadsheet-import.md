# Review spreadsheet-linked PDFs

Open a loopback KB Forge workspace on the computer that holds the XLSX and PDFs. Under **Import article**, choose **Review spreadsheet-linked PDFs**. Download files that require signing in through your normal browser. Enter the saved workbook path, one local directory or downloaded ZIP per line, the worksheet name, the link and optional title column letters, and the first data row. A blank worksheet name selects the first worksheet.

## Match and convert

1. Preview the matches. KB Forge keeps the worksheet, cell and hyperlink target in the private review. It checks relative paths and directory suffixes, then uses a unique normalized filename when it has no directory match. Open unresolved rows to choose one of the indexed PDFs. The preview leaves the collection and ID registry untouched.
2. Save the preview. Stage the next matched rows or stage individual rows with a collection document type. A document batch can hold up to 10 staged files, with the existing 16 MiB per-source and 80 MiB batch limits. Complete or skip rows to make room. A worksheet can contain up to 1,000 selected links and use up to eight source locations.
3. Select **Check isolated PDF tools** to exercise text extraction, layout inspection and figure cropping in the bounded worker. Install the packages in `requirements-pdf.txt` and Poppler with `pdfinfo`, `pdftotext`, `pdfimages` and `pdftoppm`. Choose optional local Tesseract OCR and install its English or Simplified Chinese language pack as needed. Start conversion and refresh the saved outcomes. Cancelled or interrupted rows can be retried against the reviewed source.
4. Open each ready row. Compare its source headings, cropped figures and warnings with **Inspect original PDF pages**. Edit and save the proposal, then confirm the draft. Full-page evidence stays in the private review. Use an original-PDF template when the document should retain its layout and original bytes.
5. A row with the same PDF bytes can reuse an existing import receipt. When similar documents are genuinely distinct, authorize a separate draft and record the reason in its reviewed receipt. Recover an interrupted confirmation before retrying it. A changed workbook or PDF invalidates the reviewed inputs.

The optional `spreadsheet_import` collection setting accepts `author`, `owner`, `language`, `type`, and taxonomy lists such as `categories` and `tags`. Use configured language and document type keys. Review the populated values before approval.

Use **Download title register** to export earlier and current titles for completed rows. Edit Markdown through **Revision proposals** or use the article editor. For reviewed updates that include metadata and images, import a Markdown package through **Import article** and choose **Update existing**. These update flows write revision history. Archive a completed batch before opening a new one. Keep batch files, ZIPs, worksheets and CSV registers private. The batch state is under the host account’s local KB Forge settings, outside the article exports and collection backup.

## Publishing review

Article templates can generate HTML contents from headings. Authored contents remain visible by default. If a template is configured to replace an authored link-only contents list, review the rendered output in a disposable collection. The Markdown remains available for editorial review. Generated PDFs show a visible Unicode code point where the configured fonts have no glyph. Add a suitable publishing font for the final document when needed.

## Windows rollout

First record the current launch configuration and application commit. Stop writers, verify a fresh collection backup, and rehearse against a separate restore with the current service account. On the restored collection, check relative-path matching, one editable draft with a cropped figure, an original-first PDF, and service access to live Markdown, assets and history. Compare backup bytes and article validation independently. Configure the service account’s inheritable access at the required collection folders. Retain the scoped ACLs and verify the existing backup and publication jobs.

After approving the release, run the following from a clean application checkout during an authorized maintenance window. Keep the existing task or service command and collection paths.

```powershell
& {
    $App = (Resolve-Path -LiteralPath (Read-Host 'Existing application checkout') -ErrorAction Stop).Path
    $Approved = (Read-Host 'Full verified v0.22.0 release commit').Trim()
    if ($Approved -notmatch '^[0-9a-f]{40}$') { throw 'Enter the full release commit.' }
    $Before = git -C $App rev-parse --verify HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Could not record the rollback commit.' }
    $Changes = git -C $App status --porcelain
    if ($LASTEXITCODE -ne 0 -or $Changes) { throw 'Use a clean checkout.' }
    git -C $App fetch origin tag v0.22.0
    if ($LASTEXITCODE -ne 0) { throw 'Could not fetch the stable tag.' }
    $Tagged = git -C $App rev-parse --verify 'refs/tags/v0.22.0^{commit}'
    if ($LASTEXITCODE -ne 0 -or $Tagged -ne $Approved) { throw 'The tag differs from the approved commit.' }
    Write-Host "Record the application rollback commit $Before with the verified backup."
    git -C $App merge --ff-only $Approved
    if ($LASTEXITCODE -ne 0) { throw 'The checkout could not fast-forward.' }
    $Installed = git -C $App rev-parse --verify HEAD
    if ($LASTEXITCODE -ne 0 -or $Installed -ne $Approved) { throw 'The installed commit differs from the approved release.' }
}
```

Restart the existing task or service and verify health, an existing publication, and access to representative Markdown and assets under its run identity. For application rollback, stop the upgraded process and switch the clean checkout to the full commit recorded before upgrade. Use the verified backup to restore content into a fresh location if needed. Save and reconcile any post-upgrade edits before changing the live collection target. See the [Windows upgrade and rollback procedure](upgrade-v0.18-windows.md) for the full operational sequence.
