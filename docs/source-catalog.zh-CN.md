# 搜索原始源文档

工作区的 **Sources** 页面可搜索文件名、文档标题和已提取的正文。源文档在编入索引时就可以搜索，可选择关联现有文章或创建草稿。已验证内容完全一致的副本共用一条记录，并保留各自的原始路径。内容不同的原件始终分开显示，即使提取的文本相同。

索引以只读方式访问清单数据库中的 `inventory` 和 `verified_duplicates` 视图。索引、提取文本、草稿提案和文章关联保存在当前用户的 KB Forge 应用数据目录，位于集合之外。源文件保留在原目录。源文档页面仅在本机环回工作区提供，且不随公开站点、发布 API 或集合导出。

## 在 Windows 上试运行

在能访问清单及两个源目录的账户下运行 KB Forge。请使用新的可丢弃集合，保留原迁移集合和任务。安装 Pandoc 和[本地 PDF 工具](pdf-migration.zh-CN.md)，并安装 `requirements-pdf.txt` 中用于检查图形的依赖。使用 OCR 时请安装 Tesseract 和相应语言数据。

在本地找出工程图、排版复杂的 Word 文件和普通正文文件的清单文件 ID。使用清单配置中的准确目录。默认清单路径是 `%LOCALAPPDATA%\KBForge\SourceInventory.sqlite`。

```powershell
& {
    $Pilot = Join-Path $env:LOCALAPPDATA 'KBForge\SourceSearchPilot'
    $RootA = Read-Host 'First configured inventory source root'
    $RootB = Read-Host 'Second configured inventory source root'
    $Diagram = Read-Host 'Diagram file ID'
    $Word = Read-Host 'Complex Word file ID'
    $Text = Read-Host 'Normal text file ID'
    if (-not (Test-Path -LiteralPath $Pilot)) {
        python -m kbforge $Pilot --init
        if ($LASTEXITCODE -ne 0) { return }
    }
    python -m kbforge source-catalog $Pilot index --source-root $RootA --source-root $RootB --file-id $Diagram --file-id $Word --file-id $Text
    if ($LASTEXITCODE -ne 0) { return }
    python -m kbforge $Pilot --port 8876
}
```

打开 KB Forge 显示的本机地址并选择 **Sources**。按文件名搜索三份文档，再按普通文档中的正文短语搜索。打开工程图的原始 PDF 或页面预览，检查图形、箭头和标签。用 Word 打开原件，检查表格、版式和嵌入内容，对照提取结果及提示。

每条结果的 **Original locations** 应包含预期路径。在索引前后用 `Get-FileHash -LiteralPath $Path` 检查文件，确认哈希不变。请在本地保留比对记录。

## 查看结果

- **Full text** 表示受支持的正文提取完成，且没有已知文本缺失。图形和版式仍需单独核对。
- **Partial text** 表示正文可搜索，但存在缺页、无法确认的文字或 OCR 等限制。
- **Metadata only** 表示未编入正文。旧版 Word 格式、超限文件、不可用文件或无法恢复文字的扫描件仍可按文件名和可用标题搜索。

选用 **Open original** 查看原件。PDF 保留原始格式，Word 文件保留原扩展名并可在 Word 中打开。**Preview PDF page** 通过 Poppler 渲染原页，单文件上限为 16 MiB。详情页面另列提取文本和警告。文件变更或不可读时，请更新清单并重新索引。

用 **Link existing article** 关联已有文章 ID 和语言版本。若已有可编辑的转换结果，可用 **Review a new draft** 审核 Markdown。预览提示图形、版式或文字有损失时，请对照原件再确认创建草稿。发布仍需在文章中单独操作。

三份文档通过检查后，在同一可丢弃集合中运行相同的 `index` 命令，保留两个源目录并去掉全部 `--file-id` 参数。必要时使用 `--ocr-language eng` 或 `--ocr-language chi_sim`。中途退出后可重新执行相同命令继续。安装工具或语言数据后可用 `--retry` 重试提取不完整的条目。

索引命令会显示记录、原始路径、文本覆盖率、待处理条目和不可用源的统计，并单独列出新扫描中新增、删除或更新的路径。带 `--file-id` 的运行会将当前视图限制在选定分组。完整运行后可查看全量清单。用 `python -m kbforge source-catalog COLLECTION status` 查看最新统计。
