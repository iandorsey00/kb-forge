# KB Forge v0.18.0-rc.2 验收

[English](acceptance-v0.18-rc2.md) · 简体中文

RC1（`bf8e7b8`）在 Windows 上通过全部 48 项自动检查，耗时 155.75 秒。两项辅助检查失败，一项需要改进，验收未完成。稳定版仍为 v0.17.0。

请使用独立的 RC2 工作副本和新的报告目录。图形工具会创建虚构知识库、备份 ZIP 和本机 Git 更新演练。自动和辅助检查可在同一会话中完成，并导出一份合并的证据 ZIP。原 Windows RC1 证据包含本机路径，请私下保存。

## Windows PowerShell

从准备好的 RC2 工作副本运行，并沿用已有测试环境。如需安装 Python、Chrome、Pandoc 或已锁定版本的图表包，请参阅 [Windows 测试环境](acceptance-v0.17-rc2.zh-CN.md)。

```powershell
$python = (Resolve-Path -LiteralPath '..\kbforge-rc2-venv\Scripts\python.exe' -ErrorAction Stop).Path
$env:KBFORGE_DIAGRAM_DEPS = (Resolve-Path -LiteralPath '..\kbforge-rc2-diagrams' -ErrorAction Stop).Path
$report = Join-Path $env:TEMP ("KB Forge RC2 acceptance " + [guid]::NewGuid().ToString('N'))
& $python -B .\tests\run_acceptance.py --mode both --gui --output $report
```

在 macOS 或 Linux 上，从准备好的工作副本运行 `python3 -B tests/run_acceptance.py --mode both --gui --output "$(mktemp -d)"`。终端或持续集成验证可使用 `--mode auto` 并去掉 `--gui`。

## 三项辅助检查

1. **导航和知识库识别。** 在 **Create**（新建）下找到新建文章和导入文章。从 **Settings**（设置）找到知识库文件夹，并在第二个标签页打开另一份虚构知识库。使用页眉和浏览器标签页识别知识库，并确认原标签页仍可打开原知识库的目录。
2. **设置与恢复。** 在 **Settings → Edit collection settings**（设置 → 编辑知识库设置）更改建议复审间隔并预览前后值。在 **Settings → Restore a collection from a backup**（设置 → 从备份恢复知识库）浏览选择准备好的 ZIP 和目标父文件夹。预览默认名称或手动输入的新文件夹名称，确认预览明确标出新文件夹和父文件夹。两处操作均停留在预览。
3. **更新、重启与重连。** 选择 **Prepare update rehearsal**（准备更新演练）和 **Open in separate window**（在单独窗口打开）。通过 **Settings → Updates**（设置 → 更新）检查并确认安装虚构版本 v1.1.0。保持启动器运行，等待浏览器返回目录并显示验证结果，在页脚检查版本。演练使用含空格的多层路径，以及稳定版更新所用的启动器。

通过固定任务页脚进入 **Review results**（查看结果）。下载合并 ZIP 前检查是否含有私人路径或无关资料。继续会话时，请沿用同一个工作副本和报告目录。ROC-Server 与 MAXHUB 不参与演练。发布 RC2 前须完成全面验证并获得单独授权。
