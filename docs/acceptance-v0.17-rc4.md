# KB Forge v0.17.0-rc.4 acceptance

The runner uses a disposable fictional collection served on loopback. Keep the output outside the checkout. Use a fresh directory for RC4 and reuse that directory to resume the same run.

## Windows PowerShell

These commands reuse the RC2 and RC3 test dependencies. For a new setup, install Python 3.13, Pandoc, Chrome or Chromium, and Node.js 22.12 or later. See the [dependency installation commands](acceptance-v0.17-rc2.md#setup-and-automated-checks).

```powershell
Set-Location (Join-Path $env:USERPROFILE 'dev\kb-forge-rc')
git fetch origin tag v0.17.0-rc.4
if ($LASTEXITCODE -ne 0) { throw 'Could not fetch RC4.' }
git switch --detach v0.17.0-rc.4
if ($LASTEXITCODE -ne 0) { throw 'Could not switch to RC4. Check git status.' }
$python = (Resolve-Path -LiteralPath '..\kbforge-rc2-venv\Scripts\python.exe').Path
$env:KBFORGE_DIAGRAM_DEPS = (Resolve-Path -LiteralPath '..\kbforge-rc2-diagrams').Path
& $python -B tests/run_acceptance.py --mode both --gui --output ..\kbforge-rc4-windows
```

## Linux and macOS

Activate the test environment with Python, Pandoc, Chrome or Chromium, and the [offline rendering dependencies](standard.md#install-offline-rendering-support). Run the following from the checkout.

```sh
git fetch origin tag v0.17.0-rc.4
git switch --detach v0.17.0-rc.4
python -B tests/run_acceptance.py --mode both --gui --output ../kbforge-rc4-acceptance
```

If the browser does not open, use the local URL printed in the terminal. To use the terminal interface, omit `--gui` and choose `--mode auto`, `--mode assisted --open-browser`, or `--mode both`. The full regression command is `python -B -m unittest discover -s tests`.

## Two assisted checks

Wait for the automated checks and for **Assisted workspace** to show **Ready**. The automated log follows new results near the bottom. Scroll up to read earlier checks or select **Jump to latest** to return. Workspace readiness means the fictional collection is available. The automated summary and your assessments determine acceptance.

1. **Save an article revision.** Open **Revision details** in the editor sidebar. Enter a multiline note and optional attribution, collapse the section, and reopen it. Check that the text remains, that the editor stays in place at desktop widths, and that **Save changes** is easy to find.
2. **Use the graphical runner.** Resize the divider or focus it and use the arrow keys. Hide and reopen the feedback pane. Try **Separate window mode** and **Open in separate window** to use the full browser width. Narrow windows use this layout automatically. Return to split view, revisit a task, and check that its page, feedback and attachments are still easy to find. The runner task shows the fictional import ZIP for download and copying its path.

Paste a screenshot, drop it on the attachment area, or choose a file. **Capture prepared page** starts a fresh view of the isolated test page. Paste an image to show the exact state of a page after interacting with it.

Review **Results** and select **Download report ZIP**. The filename includes the candidate, operating system, UTC export time, and a unique suffix. The archive contains `report.json`, `report.md`, and the associated evidence. Inspect it before sharing. To resume after Ctrl+C, run the same command with the same output directory. Automatic app restart after updating remains deferred.
