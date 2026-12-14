# 在 Windows 上升级到 KB Forge v0.18.0

[English](upgrade-v0.18-windows.md) · 简体中文

请在稳定版标签发布后、获准的维护窗口内执行。v0.18.0 可直接打开 v0.17.0 知识库，无需迁移，也无需因依赖清单变化而更新依赖。以下步骤适用于 Git 工作副本无本地改动且知识库单独存放的部署。

## 保留启动配置

在私有运维记录中保存现有可执行文件、参数、工作目录、运行账户、环境和依赖路径、知识库路径、监听地址、端口及浏览器访问地址。如果使用 Windows 任务计划程序，请将现有任务 XML 导出到受限备份目录，并记录启用状态和触发器。如果使用 Windows 服务或启动脚本，请保留其定义和原脚本。如果同时提供阅读服务，请另行记录站点路径和当前发布版本。

检查原有的 `/health`，并记录具有代表性的文章、图片及搜索结果。请编辑人员保存或下载未保存的草稿，完成导入及发布，然后按现有方式停止工作区。备份期间暂停可能修改知识库的写入及计划任务。凭据、任务导出及知识库 ZIP 应存放在私有位置。

## 完成备份并测试恢复

输入实际使用的程序目录、Python 可执行文件、知识库目录，以及位于程序目录和知识库之外的现有私有备份父目录。如果启动配置使用带参数的 Python 启动器，请在计划任务账户下确认该启动器选择的解释器，并在运维记录中保留这些启动参数。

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

使用普通文件工具打开恢复目录中的代表性 Markdown 文件和资源。从旧工作副本对 `$restoredPath` 运行知识库校验，记录已有结果以供升级后比较。恢复演练保持只读，因为备份中的设置可能指向正在使用的备份或发布路径。将已校验的 ZIP 和 SHA-256 摘要另存一份。如果外部管理的发布站点需要保留可恢复的版本历史或当前指针，请另行备份。确认恢复副本，并保存启动记录与回滚信息后再继续。

## 安装已验证的正式版本

使用维护者发布说明中的正式版提交号，核对标签并要求从已记录的程序提交快进。在原工作副本中执行，并沿用已有启动命令。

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

使用原账户、参数和工作目录启动同一个任务或服务。从主机检查原地址上的 `/health`，如果部署提供共享访问，再从获准客户端检查。核对页脚版本为 v0.18.0、知识库名称，以及基线中的文章、图片、搜索和已使用的 PDF、阅读服务或 API 流程。阅读服务的发布修订版应单独核对。通过检查后再恢复编辑和计划任务。

## 回滚

如果启动、健康或知识库检查失败，请停止升级后的进程。如果升级后有人保存过编辑，请先制作第二份已验证的备份，再进行内容恢复。工作副本无本地改动时，可将同一程序目录切换到已记录的提交。

```powershell
$before = (Get-Content -LiteralPath (Join-Path $backupDir 'rollback-commit.txt') -Raw -ErrorAction Stop).Trim()
$changes = git -C $app status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes -or $before -notmatch '^[a-f0-9]{40}$') { throw 'Review the checkout and rollback record.' }
git -C $app switch --detach $before
if ($LASTEXITCODE -ne 0) { throw 'Could not select the recorded rollback commit.' }
```

按原启动配置重启，核对原版本、健康状态和代表性内容。应用回滚会保留知识库当前内容。若需要恢复内容，请重新核对压缩包 SHA-256，恢复到新目录。保留当前知识库，并在更改启动目标前核对升级后产生的编辑。如果阅读站点快照也需要恢复，请单独执行发布回滚。
