# KB Forge v0.17.0-rc.3 acceptance

The runner creates a fictional bilingual collection and starts a separate loopback-only workspace. Store the output outside the checkout. Use a fresh directory when testing a different commit or fixture, and keep the same directory to resume.

## Windows PowerShell

These commands reuse the dependencies from RC2. Install Python 3.13, Pandoc, Chrome or Chromium, and Node.js 22.12 or later if you are setting up a new machine. For a new virtual environment and diagram dependency directory, see the [dependency setup](acceptance-v0.17-rc2.md#setup-and-automated-checks).

```powershell
Set-Location (Join-Path $env:USERPROFILE 'dev\kb-forge-rc')
git fetch origin tag v0.17.0-rc.3
if ($LASTEXITCODE -ne 0) { throw 'Could not fetch RC3.' }
git switch --detach v0.17.0-rc.3
if ($LASTEXITCODE -ne 0) { throw 'Could not switch to RC3. Check git status.' }

$python = (Resolve-Path -LiteralPath '..\kbforge-rc2-venv\Scripts\python.exe').Path
$env:KBFORGE_DIAGRAM_DEPS = (Resolve-Path -LiteralPath '..\kbforge-rc2-diagrams').Path
& $python -B tests/run_acceptance.py --mode both --gui --output ..\kbforge-rc3-windows
```

The runner detects a standard Chrome installation. For a custom location, set `KBFORGE_CHROME` to the executable path before launch.

## Linux and macOS

With the Python, browser, Pandoc and [offline diagram dependencies](standard.md#install-offline-rendering-support) available, use the candidate checkout and its test environment.

```sh
git fetch origin tag v0.17.0-rc.3
git switch --detach v0.17.0-rc.3
python -B tests/run_acceptance.py --mode both --gui --output ../kbforge-rc3-acceptance
```

The runner prints its local URL as a fallback if the browser fails to open. Terminal users can omit `--gui` and use `--mode auto`, `--mode assisted --open-browser`, or `--mode both`. The complete regression command is `python -B -m unittest discover -s tests`.

## Automated and assisted checks

1. Let **Automated** finish. Open a result for details or retest an individual check. Resolve blocked prerequisites before sign-off.
2. Open **Assisted**. Use **Open test page** to visit the fictional workspace. Focus on how easy the revision panel, bulk controls, fixture, and feedback tools are to find and use. The automated checks cover whether the operations work.
3. Choose an assessment and enter any feedback. The runner saves progress as you go. The import task displays the fictional ZIP's full path and offers **Copy path** and **Download ZIP**. Use **Previous**, **Next task**, or **Jump to task** to revisit assessments. Outside input controls, Alt+Left and Alt+Right move between tasks.
4. Paste an image, drop it on the attachment area, or use the file picker. **Capture prepared page** takes a fresh image of the isolated test page. To show the exact state of your open tab after interacting with it, paste or upload a screenshot. Remove any evidence you do not want to include.
5. Under **Results**, review assessments, comments, screenshots, and diagnostics, then select **Download report ZIP**. The ZIP has `report.json`, `report.md`, and the associated evidence. It distinguishes incomplete checks from completed acceptance. Review it before sharing.

Use **Pause** to leave assisted checks. Close the terminal with Ctrl+C to stop both local servers. Run the same command with the same output directory to resume. A selective retest keeps the previous result in **Superseded results**. The runner never uploads reports.

Automatic application restart and browser refresh after an update remain deferred.
