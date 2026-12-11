# KB Forge v0.18.0-rc.1 acceptance

English · [简体中文](acceptance-v0.18-rc1.zh-CN.md)

The runner creates fictional collections on loopback and puts evidence outside the separate candidate checkout. It uses the existing test dependencies and reports unavailable prerequisites. For a fresh setup, see the [Windows test environment](acceptance-v0.17-rc2.md#setup-and-automated-checks).

## Windows PowerShell

Once the RC1 tag is available, run this block to reuse the `kb-forge-rc` checkout, the existing Python environment, and the installed diagram packages.

```powershell
$tag = 'v0.18.0-rc.1'
Set-Location -LiteralPath (Join-Path $env:USERPROFILE 'dev\kb-forge-rc') -ErrorAction Stop
$changes = git status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Use a clean RC checkout before switching versions.' }
git fetch origin tag $tag
if ($LASTEXITCODE -ne 0) { throw "Could not fetch $tag." }
git switch --detach $tag
if ($LASTEXITCODE -ne 0) { throw "Could not switch to $tag." }
$python = (Resolve-Path -LiteralPath '..\kbforge-rc2-venv\Scripts\python.exe' -ErrorAction Stop).Path
$env:KBFORGE_DIAGRAM_DEPS = (Resolve-Path -LiteralPath '..\kbforge-rc2-diagrams' -ErrorAction Stop).Path
$report = Join-Path $env:TEMP ("kb-forge-$tag-" + [guid]::NewGuid().ToString('N'))
Write-Host "Acceptance output $report"
& $python -B .\tests\run_acceptance.py --mode both --gui --output $report
```

## macOS and Linux

Run from the candidate checkout in the existing test environment.

```sh
report="$(mktemp -d)"
python3 -B tests/run_acceptance.py --mode both --gui --output "$report"
```

## One assisted session

If the browser does not open, use the runner address printed in the terminal. Keep the terminal open. Once **Assisted workspace** shows **Ready**, select **Start assisted review**. The automated checks cover saved data, workspace isolation, backup and restore, update recovery, and browser reconnection. Use the three assisted tasks to assess how clear and easy these actions feel.

1. **Switch between collections.** Open **Collections** in a second tab and select the other fictional collection. Judge how easily you can tell the tabs apart and return to the original collection.
2. **Preview settings and recovery.** Preview a review interval change in **Advanced settings**. Open **Collections → Backups** and preview restoring the runner’s prepared ZIP to a new folder next to it. Use **Copy path** for the ZIP. Judge whether the previews make the proposed change and the next action clear. Stop at the previews.
3. **Rehearse an update.** Select **Prepare update rehearsal**, then **Open in separate window**. From the fictional catalog, open **Updates**, check for and confirm the fictional release. Judge whether confirmation, progress, the return to the catalog, and the installed version are easy to understand.

Use the task footer to advance. Add comments or screenshots from the fictional workspace where they help explain your assessment. Select **Review results**, review the results and attachments for private information, and download one combined evidence ZIP. To resume, reuse the same candidate checkout and output directory with the last command. Press Ctrl+C in the terminal when finished.
