# KB Forge v0.17.0-rc.4 验收

验收工具仅通过本机地址启动可丢弃的虚构知识库。请在代码目录之外为 RC4 新建输出目录。继续同一次验收时，使用原输出目录。

按照[英文版 Windows、Linux 或 macOS 命令](acceptance-v0.17-rc4.md)启动候选版。Windows 可沿用 RC2 和 RC3 的 Python 虚拟环境及图示依赖。浏览器未自动打开时，请使用终端显示的地址。去掉 `--gui` 可使用终端模式。

```text
python -B tests/run_acceptance.py --mode both --gui --output ../kbforge-rc4-acceptance
```

## 两项辅助检查

等待自动检查结束，确认 **Assisted workspace**（辅助验收工作区）显示 **Ready**（已就绪）。当阅读位置接近底部时，日志会跟随最新结果。向上滚动可查看较早结果，选择 **Jump to latest** 可返回底部。工作区就绪后即可开始评估，是否通过以自动结果和你的评估为准。

1. **保存文章修订。** 打开编辑器侧栏的 **Revision details**（修订详情）。填写多行备注和可选的修改人，折叠后再次展开。检查内容是否保留、桌面端编辑器位置是否稳定，以及 **Save changes**（保存更改）是否容易找到。
2. **使用图形验收工具。** 拖动分隔线调整宽度，也可聚焦分隔线后使用方向键。隐藏并恢复反馈面板。试用 **Separate window mode**（独立窗口模式）和 **Open in separate window**（打开测试页面）。窄屏会自动采用该布局。返回分屏后切换任务，确认对应页面、反馈和附件容易找到。工具任务提供虚构导入 ZIP 的下载和路径复制按钮。

可粘贴截图、将图片拖入附件区域，或用文件选择器添加图片。**Capture prepared page**（截取测试页面）会重新打开独立测试页面并截图。若需保留操作后的页面状态，请粘贴截图。

检查 **Results**（结果）后选择 **Download report ZIP**（下载报告 ZIP）。文件名包含候选版本、操作系统、UTC 导出时间和唯一后缀。报告内包含 `report.json`、`report.md` 及相关证据。分享前请先检查。按 Ctrl+C 停止服务，使用原命令及输出目录即可继续。应用更新后仍需手动重启。
