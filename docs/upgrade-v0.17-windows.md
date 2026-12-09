# Upgrade a Windows workspace to KB Forge v0.17.0

You can open a v0.16.0 collection with v0.17.0 without migrating it. Keep the collection outside the application checkout. These PowerShell commands assume a Git checkout at `$env:USERPROFILE\dev\kb-forge` and the Python 3.13 launcher. If your installation uses a different location or a virtual environment, use its application directory and interpreter.

## Save the rollback information and back up

Save edits on all connected devices. Finish any imports, publishing, or backups, and stop the workspace using its usual procedure. In Task Scheduler, note the task’s action, working directory, account, and arguments. Preserve the collection path, port, network binding, and any dependency settings used by the task. Prevent writes to the collection until the backup completes.

```powershell
Set-Location (Join-Path $env:USERPROFILE 'dev\kb-forge') -ErrorAction Stop
$before = git rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0) { throw 'Open the production application checkout.' }
$changes = git status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Review and preserve local changes before upgrading.' }

$collection = (Resolve-Path -LiteralPath (Read-Host 'Full production collection path') -ErrorAction Stop).Path
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$backupDir = Join-Path $env:USERPROFILE "kbforge-backups\pre-v0.17.0-$stamp"
New-Item -ItemType Directory -Path $backupDir -ErrorAction Stop | Out-Null
Set-Content -LiteralPath (Join-Path $backupDir 'rollback-commit.txt') -Value $before -Encoding ascii -ErrorAction Stop

$archive = Join-Path $backupDir 'collection.zip'
py -3.13 -m kbforge "$collection" --backup-collection --output "$archive"
if ($LASTEXITCODE -ne 0) { throw 'Collection backup failed. Keep the workspace on its existing version.' }
Write-Host "Verified backup folder $backupDir"
```

Keep this folder. If you manage a published site separately, back up its destination too to retain its release history and active pointer.

## Upgrade the application and restart

```powershell
git fetch origin main tag v0.17.0
if ($LASTEXITCODE -ne 0) { throw 'Could not fetch the stable release.' }
git switch main
if ($LASTEXITCODE -ne 0) { throw 'Could not switch to main. Review the checkout.' }
git merge --ff-only v0.17.0
if ($LASTEXITCODE -ne 0) { throw 'Could not fast-forward to v0.17.0. Review the checkout.' }
$installed = git describe --tags --exact-match HEAD --match v0.17.0
if ($LASTEXITCODE -ne 0 -or $installed -ne 'v0.17.0') { throw 'The checkout is not at v0.17.0.' }
```

Start KB Forge using the existing scheduled task or launch command. From the host, check the original application URL, including its original port. If it is shared on your network, also check from an authorized client.

```powershell
$base = (Read-Host 'Existing KB Forge workspace URL').TrimEnd('/')
(Invoke-WebRequest -UseBasicParsing -Uri "$base/health" -ErrorAction Stop).StatusCode
```

Expect HTTP 200. Open the workspace and verify the intended collection’s articles, images, and search. Check the dashboard and validation results before resuming editing or publishing. After an in-app update, use the same manual restart and checks.

## Roll back

Save and stop the workspace. If the collection changed after the upgrade, take a second backup so you can recover those changes later. Use the application checkout and the saved backup folder to select the original program version.

```powershell
Set-Location (Join-Path $env:USERPROFILE 'dev\kb-forge') -ErrorAction Stop
$backupDir = (Resolve-Path -LiteralPath (Read-Host 'Pre-upgrade backup folder') -ErrorAction Stop).Path
$before = (Get-Content -LiteralPath (Join-Path $backupDir 'rollback-commit.txt') -Raw -ErrorAction Stop).Trim()
git switch --detach "$before"
if ($LASTEXITCODE -ne 0) { throw 'Could not restore the old application version. Review the checkout.' }
```

If the collection is unchanged, restart the original workspace against it. If it changed or you need to restore it, extract the pre-upgrade ZIP to a fresh folder.

```powershell
$archive = Join-Path $backupDir 'collection.zip'
$restored = Join-Path $backupDir ('restored-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
New-Item -ItemType Directory -Path $restored -ErrorAction Stop | Out-Null
Expand-Archive -LiteralPath $archive -DestinationPath $restored -ErrorAction Stop
Get-ChildItem -LiteralPath $restored -Directory |
    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'kbforge.yaml') } |
    Select-Object -ExpandProperty FullName
```

Point the launch command or task at the printed collection directory. Keep the post-upgrade copy separate. Before resuming writes, check `/health` and the restored articles, and review any relative publication or backup paths. The checkout stays pinned to the saved commit during rollback. To resume stable updates later, switch to `main` during a planned restart.

If the issue is the published site, use the publication rollback or the backed-up destination separately. See [publication management](maintenance.md#publish-and-roll-back-releases).
