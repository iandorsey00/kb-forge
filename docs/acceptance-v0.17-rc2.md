# KB Forge v0.17.0-rc.2 acceptance

Use the RC2 candidate checkout or extracted candidate source. The runner copies only the fictional example into isolated directories, uses local loopback listeners, and saves its output outside the source tree. Archive and review the report before sharing it.

## Setup and automated checks

Install Python 3.11 or later, Pandoc, and Chrome or Chromium. Install the Python optional packages for YAML, PDF, and network checks. Set `KBFORGE_CHROME` to the browser executable. For offline Mermaid and SVG/PDF checks, follow the [rendering setup](standard.md#install-offline-rendering-support). Optional dependencies that are unavailable can cause checks to report **SKIP**. Review skipped checks before sign-off.

**Windows PowerShell**

```powershell
Set-Location (Join-Path $env:USERPROFILE 'dev\kb-forge-rc')
git fetch origin tag v0.17.0-rc.2
if ($LASTEXITCODE -ne 0) { throw 'Could not fetch RC2.' }
git switch --detach v0.17.0-rc.2
if ($LASTEXITCODE -ne 0) { throw 'Could not switch to RC2. Check git status.' }

py -3.13 -m venv ..\kbforge-rc2-venv
$python = '..\kbforge-rc2-venv\Scripts\python.exe'
& $python -m pip install -r requirements-import.txt -r requirements-pdf.txt -r requirements-network.txt websocket-client
if ($LASTEXITCODE -ne 0) { throw 'Could not install the acceptance dependencies.' }

$chrome = @(
    $env:KBFORGE_CHROME
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe"
    "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1
if (-not $chrome) { throw 'Set KBFORGE_CHROME to the installed Chrome executable.' }
$env:KBFORGE_CHROME = $chrome

$diagramDeps = Join-Path (Get-Location).Path '..\kbforge-rc2-diagrams'
New-Item -ItemType Directory -Force -Path $diagramDeps | Out-Null
Copy-Item -Path package.json, package-lock.json -Destination $diagramDeps
& npm.cmd ci --ignore-scripts --prefix $diagramDeps
if ($LASTEXITCODE -ne 0) { throw 'Could not install the locked diagram dependencies.' }
$env:KBFORGE_DIAGRAM_DEPS = (Resolve-Path -LiteralPath $diagramDeps).Path

& $python -B tests/run_acceptance.py --output ..\kbforge-rc2-windows
```

Adjust the first path if your existing kb-forge-rc checkout is elsewhere. These commands assume Python 3.13, Pandoc, Chrome, and Node.js 22.12 or later with npm. Use the same PowerShell session for the assisted command below.

**Linux shell**

```sh
python3 -m venv ../kbforge-rc2-venv
python=../kbforge-rc2-venv/bin/python
"$python" -m pip install -r requirements-import.txt -r requirements-pdf.txt -r requirements-network.txt websocket-client
export KBFORGE_CHROME="$(command -v chromium || command -v google-chrome)"
"$python" -B tests/run_acceptance.py --output ../kbforge-rc2-linux
```

Run the full suite separately with the same interpreter and environment.

```sh
python -B -m unittest discover -s tests
```

The runner checks imports, identifiers, duplicates, trash, article reviews, history, stale bulk edits, publication readiness, activation and rollback. It compares the exact restored title, revision, review deadline, ID registry, image/edition data, and history files. It verifies the published JSON document hashes, HTML paths, and draft exclusion. Browser runs capture screenshots and loopback request logs. It also checks a large fictional catalog and the long-title header at desktop, tablet, and phone widths.

## Assisted usability walkthrough

```powershell
& $python -B tests/run_acceptance.py --mode assisted --open-browser --output ..\kbforge-rc2-windows
```

```sh
"$python" -B tests/run_acceptance.py --mode assisted --output ../kbforge-rc2-linux
```

Use `--open-browser` to open each task in your browser, or follow the printed local URL. The runner prepares a fictional collection, an import package, and two published releases. Each task asks for a quick judgment about the layout, how easy an action is to find, or how much effort it takes to understand the next step. The automated run covers saving, importing, publishing, and applying rollback.

Choose **Pass**, **Fail**, **Skip**, or **Needs improvement** independently of the automated results. Add notes or attach a PNG, JPEG, or WebP screenshot from the fictional workspace. Choose **Q** to pause. Run the same assisted command to continue with the previously recorded results and collection.

Use the same output directory for both runs. Share `report.zip`. After the assisted run, the ZIP contains automated and assisted results, comments, screenshots, and logs. Review screenshots and feedback for private data. The source collection fixture is disposable and lives outside the repository.

Automatic application restart and browser refresh remain deferred. After updating an app instance, use its existing launch command or service manager.
