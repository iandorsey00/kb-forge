# Upgrade a Windows workspace to KB Forge v0.18.0

English · [简体中文](upgrade-v0.18-windows.zh-CN.md)

Use this procedure during an authorized maintenance window, after the stable tag is published. v0.18.0 opens v0.17.0 collections without a required migration or a change to the dependency manifests. These steps cover a clean Git checkout with the collection stored separately.

## Preserve the launch configuration

Private operator notes should record the existing executable, arguments, working directory, account, environment and dependency paths, collection path, bind address, port, and browser URL. If Task Scheduler owns the process, export the existing task XML to the restricted backup folder and record its enabled state and triggers. For a Windows service or a wrapper script, retain its definition and original script. Record the reader’s site path and active publication separately if the installation serves a site.

Check the existing `/health` endpoint and record a representative article, image, and search result. Ask editors to save or download pending drafts, finish imports and publishing, then stop the workspace through its existing launcher. Hold writers and scheduled jobs that could change the collection during the backup. Keep credentials, task exports, and collection ZIPs in private storage.

## Back up and test the restore

Supply the actual app directory, Python executable, collection directory, and an existing private backup parent outside both the app and the collection. If the launch uses a Python launcher with options, resolve the interpreter it selects under the scheduled account and keep those launch options in the operator notes.

```powershell
$app = (Resolve-Path -LiteralPath (Read-Host 'Existing app checkout') -ErrorAction Stop).Path
$python = (Resolve-Path -LiteralPath (Read-Host 'Existing Python executable') -ErrorAction Stop).Path
$collection = (Resolve-Path -LiteralPath (Read-Host 'Existing collection folder') -ErrorAction Stop).Path
$vault = (Resolve-Path -LiteralPath (Read-Host 'Private backup parent') -ErrorAction Stop).Path
$before = git -C $app rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0) { throw 'Could not record the current application commit.' }
$changes = git -C $app status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Preserve local changes before upgrading.' }

$backupDir = Join-Path $vault ('pre-v0.18.0-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $backupDir -ErrorAction Stop | Out-Null
Set-Content -LiteralPath (Join-Path $backupDir 'rollback-commit.txt') -Value $before -Encoding ascii -ErrorAction Stop
$archive = Join-Path $backupDir 'collection.zip'
Push-Location -LiteralPath $app
try {
    & $python -m kbforge $collection --backup-collection --output $archive
    if ($LASTEXITCODE -ne 0) { throw 'The collection backup failed.' }
} finally {
    Pop-Location
}

$verifyZip = @'
import sys
from zipfile import ZipFile
with ZipFile(sys.argv[1]) as archive:
    damaged = archive.testzip()
    if damaged is not None:
        raise SystemExit("Damaged backup member: " + damaged)
'@
& $python -c $verifyZip $archive
if ($LASTEXITCODE -ne 0) { throw 'Backup integrity verification failed.' }
$digest = (Get-FileHash -LiteralPath $archive -Algorithm SHA256 -ErrorAction Stop).Hash
Set-Content -LiteralPath (Join-Path $backupDir 'collection-sha256.txt') -Value $digest -Encoding ascii -ErrorAction Stop
$testRestore = Join-Path $backupDir 'test-restore'
New-Item -ItemType Directory -Path $testRestore -ErrorAction Stop | Out-Null
Expand-Archive -LiteralPath $archive -DestinationPath $testRestore -ErrorAction Stop
$restored = @(Get-ChildItem -LiteralPath $testRestore -Directory |
    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'kbforge.yaml') })
if ($restored.Count -ne 1) { throw 'Could not identify exactly one restored collection.' }
$restoredPath = $restored[0].FullName
Write-Host "Test restore $restoredPath"
```

Open representative Markdown and assets from the restored folder with ordinary file tools. Run collection validation from the old checkout against `$restoredPath` and retain any pre-existing findings for comparison. Keep the rehearsal read-only. Its backed-up settings can contain active backup or publication paths. Store a separate copy of the verified ZIP and SHA-256. Back up any externally managed publication whose release history or active pointer needs to be recoverable. Proceed after verifying the restored copy and saving the launch record alongside the rollback information.

## Install the exact release

Use the published release commit from the maintainer’s release notes. Verify the tag and require a fast-forward from the saved application commit. Use the same checkout and leave its configured launch command in place.

```powershell
$approved = (Read-Host 'Full verified v0.18.0 release commit').Trim()
if ($approved -notmatch '^[a-f0-9]{40}$') { throw 'Enter the full release commit.' }
git -C $app fetch origin tag v0.18.0
if ($LASTEXITCODE -ne 0) { throw 'Could not fetch the published release.' }
$tagCommit = git -C $app rev-parse --verify 'refs/tags/v0.18.0^{commit}'
if ($LASTEXITCODE -ne 0 -or $tagCommit -ne $approved) { throw 'The release tag does not match the approved commit.' }
$current = git -C $app rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0 -or $current -ne $before) { throw 'The checkout changed after the backup.' }
$changes = git -C $app status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'The checkout is no longer clean.' }
git -C $app merge --ff-only $approved
if ($LASTEXITCODE -ne 0) { throw 'Could not fast-forward. Keep the existing installation.' }
$installed = git -C $app rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0 -or $installed -ne $approved) { throw 'The checkout does not match the approved release.' }
```

Start the same task or service under its existing account, with the original arguments and working directory. Check `/health` at the original address from the host and from an authorized client if it is shared. Verify the v0.18.0 footer, collection name, the baseline article, image and search, and any PDF, reader or API workflow already in use. Check the reader’s published revision separately. Resume editing and scheduled jobs after these checks pass.

## Roll back

If startup, health, or collection checks fail, stop the upgraded process. If anyone saved changes after upgrade, preserve a second verified backup before restoring any content. When the checkout is clean, return the same application directory to the recorded commit.

```powershell
$before = (Get-Content -LiteralPath (Join-Path $backupDir 'rollback-commit.txt') -Raw -ErrorAction Stop).Trim()
$changes = git -C $app status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes -or $before -notmatch '^[a-f0-9]{40}$') { throw 'Review the checkout and rollback record.' }
git -C $app switch --detach $before
if ($LASTEXITCODE -ne 0) { throw 'Could not select the recorded rollback commit.' }
```

Restart with the original launch configuration and verify the original version, health, and representative content. Application rollback leaves the collection as it stands. If content recovery is required, check the archived SHA-256 again and restore to a fresh folder. Preserve the current collection and reconcile post-upgrade edits before changing the launch target. Use publication rollback independently if a reader snapshot also needs recovery.
