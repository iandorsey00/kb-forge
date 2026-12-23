# Review and transfer a draft collection

Use a reviewed version of KB Forge on the source and destination. The transfer command moves complete draft article groups into a compatible collection. Include every language edition of each selected article. The destination keeps its existing article IDs, settings, and publication.

## Prepare the collection on Windows

1. Create and verify a backup through Settings or with `python -m kbforge COLLECTION --backup-collection --output BACKUP_ZIP`. When the workspace uses a scheduled service account, use that established identity for collection operations that require its permissions. Preserve the existing task configuration. Store the backup, its SHA-256, the reviewed source ZIP, and the eventual transfer receipt together in private storage.
2. Use **Settings → Restore a collection from a backup** to rehearse in a separate folder. Use **Settings → Edit collection settings** to enable the required languages, document types, and custom fields. Configure a compact reference or original PDF presentation where the document type requires it. Compare the live registry, settings and source ZIP with the private preflight before planning any later production transfer.
3. Confirm the restored workspace can open an editable article and an original PDF and render a Chinese edition. The original PDF viewer needs Poppler. The generated PDF path needs the packages in `requirements-pdf.txt`. Keep draft statuses during rehearsal.

## Export and preview

Export with `python -m kbforge transfer SOURCE export ARCHIVE`. Repeat `--article ID` to select complete draft articles. With no selection, the command exports the draft groups. A group that mixes draft and non-draft editions requires a deliberate source review before export. The ZIP includes Markdown, article-local assets, and the used template and custom-field definitions, with a digest for each file. Local source folders, profiles, evidence, and source-folder receipts stay in the private source catalog.

Run the following from the **reviewed code checkout** on Windows, using the private archive and the restored destination collection. Use the independent SHA-256 values from the verified snapshots or approved preflight. A legacy KB Forge Markdown ZIP uses the verified archive SHA-256 in place of a transfer manifest. The legacy importer ignores the contents of a supplemental `KBForge-Transfer.json` file.

```powershell
& {
    $Destination = Read-Host 'Disposable restored collection folder'
    $Archive = Read-Host 'Private draft transfer ZIP'
    $Plan = Read-Host 'New private path for the reviewed plan JSON'
    $Backup = Read-Host 'Verified destination backup ZIP'
    $BackupHash = (Read-Host 'Expected backup SHA-256').Trim()
    $ArchiveHash = (Read-Host 'Expected transfer archive SHA-256').Trim()
    if ((Get-FileHash -LiteralPath $Backup -Algorithm SHA256).Hash -ne $BackupHash) {
        throw 'Backup SHA-256 differs from the verified snapshot.'
    }
    if ((Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash -ne $ArchiveHash) {
        throw 'Archive SHA-256 differs from the verified preflight.'
    }
    $LegacyArgs = @()
    if ((Read-Host 'Type LEGACY for a Markdown ZIP without a transfer manifest, or Enter') -eq 'LEGACY') {
        $LegacyArgs = @('--legacy-sha256', $ArchiveHash)
    }
    python -m kbforge $Destination --validate
    if ($LASTEXITCODE -ne 0) { return }
    python -m kbforge transfer $Destination preview $Archive $Plan @LegacyArgs
    if ($LASTEXITCODE -ne 0) { return }
    $Reviewed = Get-Content -LiteralPath $Plan -Raw | ConvertFrom-Json
    $Reviewed.id_map | ConvertTo-Json -Depth 5
    $Approval = Read-Host 'After reviewing the complete plan, enter its approval digest to apply'
    if ($Approval -ne $Reviewed.approval) { return }
    python -m kbforge transfer $Destination apply $Archive $Plan --approve $Approval @LegacyArgs
    if ($LASTEXITCODE -ne 0) { return }
    python -m kbforge $Destination --validate
}
```

The preview assigns IDs in ascending source ID order. It starts after the highest occupied, retired, reserved, or historical serial in the current destination format. Review the complete mapping, all warnings, expected language counts, source dates, and the input digest before approving. The apply command revalidates the ZIP, collection settings, destination edition fingerprints, and registry under the collection writer lock. A change requires a fresh preview. The import keeps source article IDs in front matter and rewrites structured related IDs and conventional Markdown links to transferred editions. Code examples and external URLs keep their original text.

The additive transfer keeps the source revision, update date, credited author, owner, categories and translation relationships. Confirmed source dates can use year, month, or day precision. The package expects the destination to supply any referenced collection cover PDF. A legacy package uses the `markdown/ID/LANGUAGE.md` and `markdown/ID/assets/FILE` layout. For an archive with export-only folders or unsupported metadata, review the source and export a new verified batch.

## Verify and recover

- Check the resulting articles against the private map and receipt. Confirm the intended editions are drafts, review the previously published pages and PDF output, open the original drawing and compare its digest, and check the confirmed source dates and language editions.
- After an interrupted write, stop the workspace and use `python -m kbforge transfer DESTINATION recover PLAN`. It rolls back an unfinished transfer using the collection journal. Recheck the plan and rerun apply. A completed receipt lets the same apply command report its earlier result. Receipts live under `registry/transfer-receipts` in the collection and belong with its private backup.
- Rehearse again if the verified backup, source archive, settings, or live registry changes. For recovery after a completed transfer, restore the verified backup to a separate location and check it before any approved deployment switch. Individual intentional updates use the existing Import article diff and revision checks, or a reviewed Markdown revision batch.

## Source catalog and original PDFs

Use `python -m kbforge source-catalog COLLECTION scan --source-root ROOT --source-root ROOT` to scan and rescan originals in place. The scan maintains a private inventory and a resumable extraction queue. Exact matches use byte fingerprints. The report identifies unverified or missing paths and ambiguous move matches. The alternate-edition panel offers advisory filename and title evidence, paths and available confirmed dates. A reviewer can retain both, mark a preference, or defer.

Set an original-PDF or compact conversion strategy in **Settings → Manage source profiles**, with a compatible article template. The collection can preselect a default profile for assignment previews. Saving the default leaves source assignments unchanged until a preview is approved. The original strategy can create a reviewable draft even if text extraction found no content. The original PDF is stored as a portable article asset. The workspace and PDF exports retain its bytes. The page viewer offers Fit, zoom buttons, keyboard zoom, and a hand tool for pointer drag. Larger originals can be opened as PDFs, and HTML embeds a bounded page preview when Poppler is available. Compact templates can control generated PDF covers and contents. HTML retains author-written navigation, tables, and meaningful captions.

Record source revision dates and evidence on the source detail page. Labeled dates, recognized revision tables, and dated bylines that match the author credit can suggest dates for review. Ambiguous dates and changed originals require a fresh review. Corrections retain the previous local evidence. Edit the article metadata through the normal editor with revision history. The collection setting for source drafts can use a reviewed credited author as the owner when the reviewer leaves the owner blank.

The source-folder publication preview writes revision-qualified PDFs beside verified originals only after confirmation. Repeated writes and existing destinations are checked. It reports local writes and leaves cloud sync verification to the operator. Use the explicit original-copy option when a published original PDF already exists beside its source.

Source discovery, exclusions, alternate-version decisions and optional AI eligibility review each have their own controls. Eligibility records are private local decisions tied to the reviewed source version. The public site and published API continue to export their configured published articles.
