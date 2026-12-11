# KB Forge v0.18.0-rc.1 验收

[English](acceptance-v0.18-rc1.md) · 简体中文

验收工具在本机回环地址创建虚构知识库，把证据保存在候选版的独立工作副本之外。工具会复用现有测试依赖并报告缺少的依赖。首次设置请参阅 [Windows 测试环境](acceptance-v0.17-rc2.zh-CN.md)。

## Windows PowerShell

RC1 标签可用后，运行以下命令以复用 `kb-forge-rc` 工作副本、现有 Python 环境和已安装的图表依赖。

```powershell
$tag = 'v0.18.0-rc.1'
Set-Location -LiteralPath (Join-Path $env:USERPROFILE 'dev\kb-forge-rc') -ErrorAction Stop
$changes = git status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw '请在切换版本前使用没有本地改动的候选版工作副本。' }
git fetch origin tag $tag
if ($LASTEXITCODE -ne 0) { throw "无法获取 $tag。" }
git switch --detach $tag
if ($LASTEXITCODE -ne 0) { throw "无法切换到 $tag。" }
$python = (Resolve-Path -LiteralPath '..\kbforge-rc2-venv\Scripts\python.exe' -ErrorAction Stop).Path
$env:KBFORGE_DIAGRAM_DEPS = (Resolve-Path -LiteralPath '..\kbforge-rc2-diagrams' -ErrorAction Stop).Path
$report = Join-Path $env:TEMP ("kb-forge-$tag-" + [guid]::NewGuid().ToString('N'))
Write-Host "验收结果目录 $report"
& $python -B .\tests\run_acceptance.py --mode both --gui --output $report
```

## macOS 和 Linux

在候选版工作副本中使用现有测试环境运行。

```sh
report="$(mktemp -d)"
python3 -B tests/run_acceptance.py --mode both --gui --output "$report"
```

## 一轮辅助验收

如果浏览器没有自动打开，请访问终端中显示的验收工具地址，并保持终端运行。当 **Assisted workspace**（辅助验收工作区）显示 **Ready**（已就绪）后，选择 **Start assisted review**（开始辅助验收）。自动检查覆盖保存的数据、工作区隔离、备份与恢复、更新失败后的恢复，以及浏览器重连。三个辅助任务用于判断这些操作是否清楚、容易完成。

1. **切换知识库。** 在第二个标签页打开 **Collections**（知识库），选择另一个虚构知识库。判断能否容易地区分两个标签页并返回原知识库。
2. **预览设置与恢复。** 在 **Advanced settings**（高级设置）中预览复审间隔的更改。进入 **Collections → Backups**（知识库 → 备份），预览将工具准备的 ZIP 恢复到其旁边的新目录。使用 **Copy path**（复制路径）获取 ZIP 路径。判断预览能否清楚说明拟议更改和下一步，在预览处结束。
3. **演练应用更新。** 选择 **Prepare update rehearsal**（准备更新演练），然后选择 **Open in separate window**（在独立窗口打开）。从虚构目录进入 **Updates**（更新），检查并确认虚构版本。判断确认方式、更新进度、返回目录和安装后的版本是否容易理解。

使用任务面板页脚中的按钮继续。需要说明问题时，添加评论或虚构工作区的截图。选择 **Review results**（查看结果），检查结果和附件中的隐私信息，再下载一份合并证据 ZIP。若需继续验收，请在同一候选版工作副本中用相同输出目录重新执行最后一条命令。完成后在终端按 Ctrl+C。
