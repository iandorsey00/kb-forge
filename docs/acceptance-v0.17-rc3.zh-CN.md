# KB Forge v0.17.0-rc.3 验收

验收工具会创建虚构的双语知识库，并启动仅可从本机访问的独立测试工作区。请将输出保存到代码目录之外。更换提交或测试数据时请使用新目录。恢复验收时请使用原目录。

按照[英文指南中的 Windows PowerShell 或 Linux 与 macOS 命令](acceptance-v0.17-rc3.md)切换至 RC3 并启动验收工具。Windows 可沿用 RC2 的 Python 虚拟环境以及 Mermaid 依赖目录。新环境需要 Python、Pandoc、Chrome 或 Chromium，以及 Node.js 和[离线渲染依赖](standard.zh-CN.md)。浏览器未自动打开时，请使用终端显示的本机地址。

```text
python -B tests/run_acceptance.py --mode both --gui --output ../kbforge-rc3-acceptance
```

在终端中运行时，可省略 `--gui`，并选择 `--mode auto`、`--mode assisted --open-browser` 或 `--mode both`。完整回归命令为 `python -B -m unittest discover -s tests`。

## 验收步骤

1. 等待 **Automated**（自动检查）结束。展开单项结果查看诊断或重测。签收前请解决依赖缺失等阻止项。
2. 打开 **Assisted**（辅助验收），通过 **Open test page**（打开测试页面）进入虚构工作区。重点评价修订详情、批量编辑、测试文件和反馈工具是否容易找到并使用。操作的功能正确性由自动检查验证。
3. 选择结果并填写反馈。进度会自动保存。导入任务显示虚构 ZIP 的完整路径，并提供复制路径和下载按钮。可通过上一项、下一项或任务选择列表返回已评估的任务。焦点不在输入控件中时，可用 Alt+左方向键和 Alt+右方向键切换任务。
4. 可直接粘贴图片、将文件拖入附件区域，或打开文件选择器。**Capture prepared page**（截取测试页面）会重新打开独立测试页面并截图。若需保留当前标签页操作后的画面，请粘贴或上传截图。导出前可移除不需要的附件。
5. 在 **Results**（结果）中检查评估、评论、截图和诊断，再选择 **Download report ZIP**（下载报告 ZIP）。ZIP 包含 `report.json`、`report.md` 和相关证据，并区分未完成与已完成的验收。分享前请先检查。

使用 **Pause**（暂停）退出辅助验收。按 Ctrl+C 停止两个本机服务。以相同命令和输出目录重新启动即可继续。单项重测会在 **Superseded results**（历史结果）中保留先前结果。验收工具不会上传报告。

应用更新之后仍需手动重启和刷新浏览器。
