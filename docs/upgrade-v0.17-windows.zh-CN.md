# 在 Windows 上将生产工作区升级至 KB Forge v0.17.0

v0.17.0 可直接打开 v0.16.0 知识库，无需迁移。请将知识库放在应用检出目录之外。以下 PowerShell 命令假设应用位于 `$env:USERPROFILE\dev\kb-forge`，并使用 Python 3.13 启动器。如果使用其他路径或虚拟环境，请改用生产应用的目录及解释器。

## 保存回滚信息并备份

在所有已连接设备上保存编辑。等待导入、发布或备份结束，然后按原方式停止工作区。如果使用任务计划程序，请记录任务操作、工作目录、运行账户和参数。保留知识库路径、端口、监听参数及依赖配置。备份完成前请暂停向知识库写入。

```powershell
Set-Location (Join-Path $env:USERPROFILE 'dev\kb-forge') -ErrorAction Stop
$before = git rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0) { throw '请打开生产应用的 Git 检出目录。' }
$changes = git status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw '请检查并保存本地改动后再升级。' }

$collection = (Resolve-Path -LiteralPath (Read-Host '生产知识库完整路径') -ErrorAction Stop).Path
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$backupDir = Join-Path $env:USERPROFILE "kbforge-backups\pre-v0.17.0-$stamp"
New-Item -ItemType Directory -Path $backupDir -ErrorAction Stop | Out-Null
Set-Content -LiteralPath (Join-Path $backupDir 'rollback-commit.txt') -Value $before -Encoding ascii -ErrorAction Stop

$archive = Join-Path $backupDir 'collection.zip'
py -3.13 -m kbforge "$collection" --backup-collection --output "$archive"
if ($LASTEXITCODE -ne 0) { throw '知识库备份失败，请继续使用原有版本。' }
Write-Host "已校验的备份目录 $backupDir"
```

请保留此目录。如果单独托管发布站点，也请备份发布目标目录，以保留发布历史和当前版本的指向。

## 升级并重启应用

```powershell
git fetch origin main tag v0.17.0
if ($LASTEXITCODE -ne 0) { throw '无法获取稳定版。' }
git switch main
if ($LASTEXITCODE -ne 0) { throw '无法切换到 main，请检查当前检出目录。' }
git merge --ff-only v0.17.0
if ($LASTEXITCODE -ne 0) { throw '无法快进到 v0.17.0，请检查分支。' }
$installed = git describe --tags --exact-match HEAD --match v0.17.0
if ($LASTEXITCODE -ne 0 -or $installed -ne 'v0.17.0') { throw '当前检出版本不是 v0.17.0。' }
```

通过原任务或启动命令运行 KB Forge。在主机上检查原工作区地址和端口。如果工作区供其他设备访问，也请从获授权的客户端检查。

```powershell
$base = (Read-Host '原 KB Forge 工作区地址').TrimEnd('/')
(Invoke-WebRequest -UseBasicParsing -Uri "$base/health" -ErrorAction Stop).StatusCode
```

预期状态码为 HTTP 200。随后确认打开的是目标知识库，并检查文章、图片和搜索。在恢复编辑或发布之前，请查看维护主页及校验结果。如果使用应用内更新，请按同样步骤手动重启和检查。

## 回滚

保存并停止工作区。若升级后知识库已有更改，请先再备份一份，以便日后恢复。随后在应用目录中使用升级前保存的提交切换版本。

```powershell
Set-Location (Join-Path $env:USERPROFILE 'dev\kb-forge') -ErrorAction Stop
$backupDir = (Resolve-Path -LiteralPath (Read-Host '升级前备份目录') -ErrorAction Stop).Path
$before = (Get-Content -LiteralPath (Join-Path $backupDir 'rollback-commit.txt') -Raw -ErrorAction Stop).Trim()
git switch --detach "$before"
if ($LASTEXITCODE -ne 0) { throw '无法恢复旧版应用，请检查当前检出目录。' }
```

若知识库未更改，可直接用原启动命令恢复。如果升级后有更改或需要恢复知识库，请把旧备份解压到新目录。

```powershell
$archive = Join-Path $backupDir 'collection.zip'
$restored = Join-Path $backupDir ('restored-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
New-Item -ItemType Directory -Path $restored -ErrorAction Stop | Out-Null
Expand-Archive -LiteralPath $archive -DestinationPath $restored -ErrorAction Stop
Get-ChildItem -LiteralPath $restored -Directory |
    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'kbforge.yaml') } |
    Select-Object -ExpandProperty FullName
```

将启动命令或任务的知识库参数指向输出的目录，单独保留升级后的副本。恢复写入前，请检查 `/health` 和已恢复的文章，并核对相对的发布及备份路径。回滚期间应用固定在原提交。需要恢复稳定更新时，请在计划重启期间切换回 `main`。

若问题出在已发布站点，请单独回滚发布版本或恢复目标目录。参阅[维护指南](maintenance.zh-CN.md)。
