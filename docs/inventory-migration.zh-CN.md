# 从源文档清单迁移文章草稿

请在保存清单且能读取源目录的计算机上运行此命令。Windows 的默认清单路径是 `%LOCALAPPDATA%\KBForge\SourceInventory.sqlite`。数据库需提供 `inventory` 和 `verified_duplicates` 两个视图。KB Forge 以只读方式打开数据库。

首次试运行请使用可丢弃的集合。确认 OneDrive 文件在本地可用，并选用适合源文档的语言和文档类型。请安装 Pandoc 和 [PDF 转换工具](pdf-migration.zh-CN.md)。扫描版 PDF 如需 OCR，还需安装 Tesseract 及相应的语言数据。

## 生成计划和转换

请在 KB Forge 源码目录中使用运行 KB Forge 的 Python 环境执行。示例使用虚构的负责人和空白集合的 `article` 模板。

```powershell
& {
    $PilotCollection = Join-Path $env:LOCALAPPDATA 'KBForge\MigrationPilot'
    python -m kbforge $PilotCollection --init
    if ($LASTEXITCODE -ne 0) { return }
    python -m kbforge inventory-migration $PilotCollection plan --owner 'Pilot reviewer' --language en-US --type article
    if ($LASTEXITCODE -ne 0) { return }
    python -m kbforge inventory-migration $PilotCollection convert
}
```

用 `plan --inventory PATH` 指定其他位置的清单。计划会显示任务目录并保留每个原始路径。经验证内容完全一致的文件共用一个队列条目。生成计划时会核对文件大小和修改时间、有记录的已验证重复文件哈希值，并保存哈希值供之后的转换和应用操作核对。缺失、变更、未验证、不可读、为空、超限和格式不支持的文件会列在计划中。DOCX 和 PDF 单个文件最大为 16 MiB。DOC 和 DOCM 文件需另行审核。

转换按顺序进行，并保存每个已完成的结果。中途退出后，再次运行 `convert` 即可继续。解决错误后，可用 `convert --retry ENTRY` 重试指定条目。对扫描版 PDF 使用 `convert --ocr-language eng` 或 `convert --ocr-language chi_sim`。任务会保存 OCR 设置，恢复时继续使用。用 `--ocr-language off` 关闭 OCR。

## 审核和应用

下表中的子命令均以 `python -m kbforge inventory-migration COLLECTION` 开头，使用同一个任务。

| 操作 | 用途 |
| --- | --- |
| `status` | 查看条目编号、源文件问题、转换状态和审核决定。 |
| `approve --clean` | 一次批准已通过验证且没有内容警告或疑似匹配的草稿。 |
| `review ENTRY` | 查看 Markdown、原始路径、验证结果及疑似匹配的文章。 |
| `review ENTRY --output FILE` | 将 Markdown 预览保存为集合外的新文件。 |
| `review ENTRY --markdown FILE` | 载入修订后的 Markdown，并将条目设回待审核。 |
| `approve ENTRY` | 逐条批准。核对 OCR 或 PDF 图片缺失等警告后，加上 `--acknowledge-warnings`。确认与疑似匹配的文章不同且需另建草稿时，加上 `--separate`。 |
| `skip ENTRY` | 跳过该条目。 |
| `apply` | 创建草稿前，检查所有已批准条目的源文件、提案内容、集合设置和重复检测结果。 |
| `mappings` | 输出 JSON，包含每个原始路径、审核状态及已创建草稿的文章 ID 和语言。 |

预检发现集合中的匹配或验证结果有变时，请重新审核和批准受影响的条目。如果源文件内容有变，请跳过该条目，用更新后的清单生成新任务。创建独立任务时，在 `COLLECTION` 与子命令之间加上 `--job DIRECTORY`，之后每次运行该任务的命令时都使用同一目录。

应用操作通过 KB Forge 的导入流程逐个创建草稿。每次创建前都会再次检查，因此先创建的草稿若引入新的疑似匹配，剩余条目会暂停。已保存的草稿会留在集合中。中断后再次运行 `apply`，程序会恢复已有导入记录并继续处理，以免重复创建草稿。

请保留任务目录。其中包含私有路径、Markdown 提案及恢复记录。目录里的 SQLite 文件 `job.sqlite` 提供 `migration_results` 视图。例如，`SELECT original_path, article_id, language FROM migration_results WHERE article_id IS NOT NULL` 会为已创建草稿对应的每个原始路径返回一条记录。
