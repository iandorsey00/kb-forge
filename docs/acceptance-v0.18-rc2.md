# KB Forge v0.18.0-rc.2 acceptance

English · [简体中文](acceptance-v0.18-rc2.zh-CN.md)

RC1 (`bf8e7b8`) passed 48 of 48 automated Windows checks in 155.75 seconds. Two assisted checks failed and one needed improvement. Acceptance was incomplete. The stable release remains v0.17.0.

Work from a dedicated RC2 checkout and use a fresh report directory. The graphical runner creates fictional collections, a backup ZIP, and a local Git update rehearsal. It can run automated and assisted checks in the same session and export one evidence ZIP. Keep the original Windows RC1 evidence private because it contains local paths.

## Windows PowerShell

Run from the prepared RC2 checkout using the existing test environment. See the [Windows test setup](acceptance-v0.17-rc2.md#setup-and-automated-checks) if you need Python, Chrome, Pandoc, or the pinned diagram packages.

```powershell
$python = (Resolve-Path -LiteralPath '..\kbforge-rc2-venv\Scripts\python.exe' -ErrorAction Stop).Path
$env:KBFORGE_DIAGRAM_DEPS = (Resolve-Path -LiteralPath '..\kbforge-rc2-diagrams' -ErrorAction Stop).Path
$report = Join-Path $env:TEMP ("KB Forge RC2 acceptance " + [guid]::NewGuid().ToString('N'))
& $python -B .\tests\run_acceptance.py --mode both --gui --output $report
```

On macOS or Linux, run `python3 -B tests/run_acceptance.py --mode both --gui --output "$(mktemp -d)"` from the prepared checkout. Use `--mode auto` without `--gui` for terminal or CI verification.

## Three assisted checks

1. **Navigation and collection identification.** Find **New article** and **Import article** under **Create**. In **Settings**, find the collection folder and open the other fictional collection in a second tab. Use the header and browser tab to identify each collection. Check that the original tab still opens its original catalog.
2. **Settings and restoration.** In **Settings → Edit collection settings**, change the suggested review interval and preview the before and after values. In **Settings → Restore a collection from a backup**, browse to the prepared ZIP and select a destination parent. Preview the default or an explicit new folder name. Verify that the preview identifies the new folder and its parent. Stop at both previews.
3. **Update, restart, and reconnection.** Select **Prepare update rehearsal** and **Open in separate window**. In **Settings → Updates**, check for the fictional v1.1.0 release and confirm installation. Keep the launcher running and wait for the browser to return to the catalog with the verified update result. Check the version in the footer. The rehearsal exercises a deep path with spaces and the same launcher used for stable updates.

Use the persistent task footer to go to **Review results**. Review the evidence for private paths or unrelated data before downloading the combined ZIP. To resume, reuse the same checkout and report directory. Keep production systems and collections outside the rehearsal. Publish RC2 only after comprehensive verification and separate authorization.
