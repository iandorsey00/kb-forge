# KB Forge v0.18.0-rc.3 验证

[English](acceptance-v0.18-rc3.md) · 简体中文

RC3 改进未保存编辑的恢复。导航和知识库识别、设置和恢复、受监控更新的重启与重连均沿用 RC2（`210723d`）在 Windows 上通过的辅助验收结果。原 Windows 证据继续对应 RC2。托管自动检查针对 RC3 运行，其中包括两项新的恢复检查。使用新的自动验收报告，并单独参照 RC2 中未变更流程的辅助验收结果。

## 定向安全检查

仅使用虚构知识库。[自动化浏览器测试](../tests/test_browser.py)覆盖两种故障场景，并验证实际下载的本机文件和已保存文章。如需补充定向浏览器检查，可在测试工作区重启后，或在另一编辑器保存较新修订版后，保留原编辑器并尝试点击 **Save changes**（保存更改），触发过期表单的拒绝。

1. 重新载入前点击 **Download recovery copy**（下载恢复副本）。打开文本文件，检查是否包含当前 Markdown、已修改字段、文章编号及开始编辑时的修订号。文件用于手动恢复，其中可能包含私密的文章内容。
2. 点击 **Open latest editor in a new tab**（在新标签页打开最新编辑器），比较已保存的文章和恢复文件。仅复制需要保留的改动，核对其间保存的修订版后，再从新编辑器显式保存。

## 全面自动检查

沿用现有浏览器、Pandoc、Python 及图表依赖，运行完整回归和自动验收。将证据写入工作副本之外的新目录。以下命令仅运行自动检查。

```sh
python -B -m unittest discover -s tests -v
python -B tests/run_acceptance.py --mode auto --output "$(mktemp -d)"
```

在 Windows 上使用既有测试 Python，并为第二条命令在 `$env:TEMP` 下指定一个新目录。托管验证覆盖 Windows、Intel 和 Apple 芯片的 macOS，以及使用 Python 3.11 和 3.13 的 Ubuntu。
