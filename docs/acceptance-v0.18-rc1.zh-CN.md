# 里程碑 A 验收

[English](acceptance-v0.18-rc1.md) · 简体中文

使用候选版的独立工作副本，在其中运行命令。请准备 Git、Python 3.11 或更高版本与 Pandoc。可复用上一版本的测试环境，也可安装现有的 [PDF 和浏览器测试依赖](../README.zh-CN.md)及[离线图表工具](standard.zh-CN.md)。验收工具会列出缺少的依赖，在本机回环地址创建虚构知识库，并把证据保存在代码目录之外。

Windows PowerShell

```powershell
$report = Join-Path $env:TEMP ('kb-forge-a-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
py -3.13 -B tests/run_acceptance.py --mode both --gui --output $report
```

macOS 和 Linux

```sh
report="$(mktemp -d)"
python3 -B tests/run_acceptance.py --mode both --gui --output "$report"
```

打开终端中显示的验收工具地址。保持终端运行，等待自动测试和辅助工作区准备完成。若必需检查失败或跳过，请随同一份 ZIP 提交结果。

完成三个简短任务，反馈入口是否好找、信息是否清楚，以及哪里容易犹豫。自动测试会检查保存的文件、重启失败后的回滚，以及重启前打开的表单能否安全失效。

1. **切换知识库。** 在 **Collections**（知识库）中用另一个标签页打开第二个虚构知识库。检查两个标签页的标题和路径是否能清楚识别知识库。可尝试在一个标签页留下未保存的修改，并在另一个标签页继续操作，观察返回原编辑页是否方便。
2. **预览设置与恢复。** 展开 **Advanced settings**（高级设置），更改建议复审间隔，然后选择 **Preview settings**（预览设置）。检查预览能否清楚说明影响和应用方式。进入 **Backups**（备份），选择将备份恢复到新目录。使用工具准备的 ZIP，并在其旁边指定一个新目录。检查恢复前后状态是否清楚。
3. **演练应用更新。** 选择 **Prepare update rehearsal**（准备更新演练），然后打开测试工作区。从窗口中的任一页面进入 **Updates**（更新），检查并确认虚构稳定版。查看能否理解更新进度、自动返回原页面以及安装后的版本。演练使用独立的本机 Git 仓库和虚构版本。

使用任务面板页脚中的按钮继续。需要说明问题时，再添加截图或评论。选择 **Review results**（查看结果），确认报告中没有隐私信息，再下载合并证据 ZIP。若需继续验收，请在同一工作副本中使用相同输出目录重新运行。完成后按 Ctrl+C 停止工具。
