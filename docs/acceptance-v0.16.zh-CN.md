# KB Forge v0.16.0-rc.2 验收

请分别在 Windows 和 Linux 上测试。使用独立的程序目录、虚构知识库和 8776 端口，生产实例继续单独运行。若要用私有资料测试，请先备份，并使用单独的知识库副本。

## 1. 启动指定的候选版本

先安装 Git、Python 3.11 或更高版本及 Pandoc。测试 PDF 和图示时，请安装相应的可选依赖，参阅[离线图示配置](standard.zh-CN.md#安装离线渲染依赖)。在空白测试目录中操作。

**Windows PowerShell**

```powershell
git clone https://github.com/iandorsey00/kb-forge.git kb-forge-rc
Set-Location kb-forge-rc
git fetch origin tag v0.16.0-rc.2
git switch --detach v0.16.0-rc.2
Copy-Item -Recurse .\example ..\kbforge-rc-collection
py -3.13 -m pip install -r requirements-import.txt -r requirements-pdf.txt
py -3.13 -m kbforge ..\kbforge-rc-collection --port 8776
```

**Linux**

```sh
git clone https://github.com/iandorsey00/kb-forge.git kb-forge-rc
cd kb-forge-rc
git fetch origin tag v0.16.0-rc.2
git switch --detach v0.16.0-rc.2
cp -R example ../kbforge-rc-collection
python3 -m venv ../kbforge-rc-venv
../kbforge-rc-venv/bin/python -m pip install -r requirements-import.txt -r requirements-pdf.txt
../kbforge-rc-venv/bin/python -m kbforge ../kbforge-rc-collection --port 8776
```

打开 `http://127.0.0.1:8776/`。在第二个终端检查运行状态。Windows 使用 `Invoke-RestMethod http://127.0.0.1:8776/health`，Linux 使用 `curl --fail http://127.0.0.1:8776/health`。重启时使用相同的目录、端口及环境设置。若采用专用局域网测试实例，请保持原监听参数及地址。

## 2. 导入并更新虚构文章

1. 下载英文和简体中文编写规范，核对模板、`$next_number` 和虚构示例。
2. 将[英文验收指南中的示例](acceptance-v0.16.md#2-import-and-revise-a-fictional-article)保存为独立的 Markdown 文件。选择 **Import article**，确认预览建议编号为 `FIELD-000005`。取消后再次上传，核对编号相同。确认并检查草稿状态和修订版 1。
3. 再次上传同一文件，验证重复提示，并确认独立导入需要额外确认。取消本次导入。
4. 更改文件中的一行正文并上传。选择更新现有文章、目标编号并刷新预览。在另一个标签页打开已保存的文章，先保存另一处修改。确认原导入时应提示存在新的修改，同时保留刚保存的内容。
5. 刷新导入预览，核对后确认。检查编号保持不变、修订号递增，并在 `history/imports/<ID>/` 找到更新前的版本。如果再次导入相同内容，修订号和快照数量应保持不变。
6. 将一份副本的 `type` 改为未配置的值。预览后选择有效模板，确认缺少的必填章节会提示错误，补齐后再确认。

### RC2 工作区检查

1. 在预览中切换新导入、更新现有文章与保留迁移编号，核对界面只显示当前方式的字段。更改设置后，确认操作应停用，直到刷新预览。
2. 重新上传编号相同的文章包，使用建议的更新操作，检查修订号变化与 Markdown 对比。只有在检测到重复项且选择独立导入时，才应显示额外的授权选项。
3. 用 Tab 和空格键操作确认复选框。点击标签应只切换相应选项。确认移至回收站和永久删除在视觉上与日常操作分开。
4. 更改目录搜索、语言、状态、排序、分组及视图。打开文章、返回、重启程序后重新打开目录，确认偏好仍然有效。核对显式 URL 值优先，并验证重置恢复默认值。在同一端口换用另一个知识库，核对偏好相互隔离。

## 3. 恢复文章与验证图示

1. 在测试文章中选择 **Manage article → Move to trash**，核对确认信息及目录移除。恢复并检查内容和编号。再次移至回收站并永久删除，然后确认下一次导入使用不同编号。
2. 打开 **Diagram diagnostics** 并启动离线检查。通过 **Images** 插入 `tests/fixtures/diagrams/cabinet.svg`，并使用编辑器按钮插入 Mermaid。检查分屏、预览、已保存文章与品牌 PDF。在文章包中确认仍包含原始 Mermaid 代码与 SVG。
3. 备份测试知识库并解压到新位置，核对文章、快照和回收站内容。已发布内容会保留到托管站点成功重新发布为止。

## 4. 验证更新保护与重启

1. 在候选版打开 **Updates**。当前通过标签检出，页面应提示使用 Git 进行更新。候选版需要显式安装。
2. 在单独的 v0.15.0 `main` 检出目录中确认 **Updates** 不会提供候选版。候选版提交不在稳定分支上。可从候选版目录运行 `python -m unittest discover -s tests -p test_update.py`，用虚构 Git 上游测试改进后的更新器。Windows 可使用 `py -3.13`，Linux 可使用虚拟环境解释器。
3. 保存编辑内容，以 Ctrl+C 或启动该实例时使用的服务或计划任务停止候选版。用相同的命令及环境重启。确认知识库及端口保持不变，`GET /health` 成功，并能重新打开之前的文章链接。
4. 本候选版暂缓自动重启及浏览器自动刷新。重启失败时，请检查控制台或服务日志、端口、Pandoc 及可选依赖路径。必要时从原有稳定版启动，并使用已验证的备份或测试副本。

记录操作系统、Python 版本以及第一个失败步骤。文章内容、截图、监听地址和本机路径应保留在私有验收记录中。
