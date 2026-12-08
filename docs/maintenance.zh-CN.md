# 维护 KB Forge 知识库

## 检查和导入文章

在工作区打开 **Import article**（导入文章），选择独立 Markdown 文件、单篇文章目录的 ZIP 或 KB Forge 导出的 ZIP。若 ZIP 包含多篇文章，每次确认导入一篇。需要恢复相互链接的整套文章时，请恢复知识库备份。

在工作区主页打开 **Tools**（工具），选择编写规范的语言，然后选择 **Download specification**（下载规范）。规范使用当前知识库的模板、字段和编号规则，并提供虚构示例。规范不包含现有文章内容、其他无关设置或自定义字段默认值。

若收到标准 YAML 元数据，请在 KB Forge 使用的 Python 环境中安装可选解析器。使用 JSON 元数据或无元数据的 Markdown 时，无需安装此依赖。

```sh
python -m pip install -r requirements-import.txt
```

更改导入方式、标题、负责人、语言、文档类型、Markdown 或附加 JSON 元数据后，选择 **Refresh preview**（刷新预览）。确认前检查校验结果和渲染预览。预览和取消均不会改动知识库或保留编号。工作区最多在内存中保留三个预览，每个保留 30 分钟。预览过期或工作区重启后，请重新上传。

- **Import as new**（作为新文章导入）分配下一个完整编号，各版本均从草稿修订版 1 开始。源文件可使用 `$next_number`，也可以省略编号。
- **Preserve existing ID**（保留原编号）适用于迁移及恢复，保留源文件中的修订号和生命周期状态。此模式需要明确且尚未保留的编号。已保留编号的文章应从回收站恢复。以此模式导入的已发布版本可在下次发布时上线。
- **Update an existing article**（更新现有文章）保留原编号、发布状态、其他语言版本和原有资源。实质变更会增加受影响版本的修订号。替换前，KB Forge 会将原文章目录保存到 `history/imports/<ID>/`。若替换的图片仍被本次未导入的版本引用，请为图片使用新文件名，或一并导入这些版本。

发现相同编号、原导入来源、相同 Markdown 和图片、相似标题或正文时，系统会提示。可选择更新现有文章、取消，或明确确认单独导入。使用相对路径引用本地图片和其他语言版本。确认前请解决阻止导入的错误。缺少可选 Mermaid 渲染器时会显示警告。损坏的文章包、不支持的文件及不安全路径会被拒绝。

命令行支持相同流程，也可直接传入文章目录。使用 `--import-source ID` 从批量导出包选择一篇文章。使用 `--preserve-import-id` 保留编号，使用 `--update-import-id ID` 更新文章。存在重复提示时，使用 `--import-separately` 明确确认独立导入。

```sh
python -m kbforge work-collection --import-article counter.zip
python -m kbforge work-collection --import-article counter.zip --apply
python -m kbforge work-collection --authoring-spec --spec-language zh-CN
```

旧命令 `--import-package` 仍保留源编号。检查重复提示后，如需单独导入，请加上 `--import-separately`。

## 停用、移至回收站与恢复

打开文章，展开 **Manage article**（管理文章）。停用过时知识可保留其历史及引用。移至回收站会从当前知识库移出该文章的所有版本和资源。确认前检查语言版本、资源、入站引用以及检测到的托管发布。

移至回收站后，其他文章中的 Markdown 链接和相关文章引用保持原样。重新发布前，请修复失效引用。已发布副本、下载的 PDF 和以前导出的站点独立于源知识库。要移除或更新这些副本，请重新发布托管站点或替换已分发的导出文件。

从工作区主页打开 **Trash**（回收站），可恢复文章或永久删除回收站中的文件。永久删除前，请确认已保存所需的备份。编号始终保留。选择 **Assign next article ID**（分配下一个文章编号）可预览新编号和将更新链接或相关文章编号的文件。应用后，旧编号仍保留，各版本修订号及附件也会保留。

知识库备份包含回收站、导入前快照和编号保留记录。请解压到新目录，检查文章、图片和回收站，再切换到恢复后的知识库。若需要撤销某次导入更新，请停止工作区并备份知识库，然后用相应的导入前快照替换当前文章目录。将原目录移到知识库之外，直到确认恢复成功。文章 ZIP 只包含可迁移的语言版本和资源，回收站、导入前快照及编号登记均随知识库备份保存。

## 检查图示渲染环境

在工作区主页打开 **Diagram diagnostics**（图示渲染诊断），或运行 `python -m kbforge --diagram-status`。运行离线检查以验证 Mermaid、SVG 栅格化和 PDF 依赖。有关 Node.js、Chrome 或 Chromium 以及固定版本的绘图依赖，请参阅[离线渲染配置](standard.zh-CN.md#安装离线渲染依赖)。

在诊断页面显示的位置创建本机 `diagrams.json`，即可为本机或服务账户保存路径。使用绝对路径，修改后重启 KB Forge。配置文件置于知识库之外，也不会进入知识库备份。环境变量优先于此文件。

```json
{
  "dependencies": "C:/Tools/KBForge/diagrams",
  "node": "C:/Tools/Node/node.exe",
  "chrome": "C:/Tools/Chrome/chrome.exe"
}
```

使用 `KBFORGE_DIAGRAM_CONFIG` 可指定其他本机配置文件。使用 `KBFORGE_DIAGRAM_DEPS`、`KBFORGE_NODE` 和 `KBFORGE_CHROME` 可分别覆盖各项路径。
