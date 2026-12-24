# Changelog · 更新日志

## v0.23.0 · Publication layouts and catalog navigation · 发布版式与目录导航

- Choose Letter (default) or A4 and standard or centered artwork PDF layouts in collection settings. Cover note continuation lines align with the start of the note. Unsupported PDF glyphs use hollow squares.
- 在知识库设置中选择 Letter（默认）或 A4 纸张以及标准版式或居中插图版式。封面说明续行使用悬挂缩进。PDF 不支持的字符显示为空心方框。
- Generate linked article contents, review removal of obsolete contents lists, and download original PDFs from the download menu.
- 自动生成文章目录链接，可审核并清理旧目录列表，并从下载菜单获取原始 PDF。
- Organize article details, hide redundant names beside logos, and navigate filtered catalog results with numbered links or a direct page jump.
- 整理文章信息，可隐藏标识旁的重复名称，并通过页码或输入页码浏览筛选结果。

## v0.22.0 · Spreadsheet document import · 电子表格文档导入

- Review spreadsheet-linked PDFs from local folders or downloaded ZIPs. Save per-row outcomes, resume conversion, and confirm drafts with duplicate evidence. [Spreadsheet import guide](docs/spreadsheet-import.md)
- 从本机文件夹或已下载的 ZIP 审核电子表格链接的 PDF。按行保存结果、继续转换，并根据重复项证据确认草稿。
- Recover editable headings and bounded figure crops, with original-page evidence and optional local OCR. Original-first templates preserve PDF bytes.
- 提取可编辑标题和限额图像裁剪，提供原始页面证据和可选的本机 OCR。原始 PDF 模板逐字节保留 PDF。
- Preserve collection-inherited Windows file access during imports, restores, and revision recovery. Add catalog pagination, automatic HTML contents and visible fallback for missing PDF glyphs.
- 导入、还原和修订恢复时保留 Windows 知识库继承的文件权限。新增目录分页、自动 HTML 目录和 PDF 缺失字符的可见替代文本。

## v0.21.0 · Reviewed document migration · 文档迁移审核

- Scan and classify originals in place. Review source revisions, conversion fidelity, and original-first drafts in the private source catalog.
- 就地扫描和分类原始文档。在本地源目录中审核源版本、转换保真度和原始 PDF 草稿。
- Preserve original PDFs byte for byte, with rendered page previews and optional compact reference layouts.
- 逐字节保留原始 PDF，提供页面预览和可选的紧凑参考版式。
- Preview a private draft transfer and sequential destination IDs before applying the batch. Recover interrupted writes through the collection journal.
- 在导入前审核私有草稿包及目标编号，并通过知识库日志恢复中断的写入。

## v0.20.0 · Revision proposals · 修订提案

- Export selected language editions or the full collection as editable Markdown. Import edited ZIPs, including ZIPs with an enclosing folder from Windows Compress to. [Revision batch guide](docs/maintenance.md#review-a-markdown-revision-batch)
- 导出所选语言版本或整个知识库的可编辑 Markdown。导入编辑后的 ZIP，支持 Windows 压缩时添加的外层文件夹。[修订批次指南](docs/maintenance.zh-CN.md#审核-markdown-修订批次)
- Review diffs and save approval decisions by article. Apply approved revisions together after validation and conflict checks, with recovery snapshots available in revision history.
- 按文章查看差异并保存审核决定。通过校验和冲突检查后批量应用已批准的修订，并可在修订历史中查看恢复快照。
- Aligned the workspace header and footer with page content. The acceptance runner includes automated proposal checks and two assisted walkthroughs.
- 将工作区页眉和页脚与页面内容对齐。验收运行器新增修订提案自动检查和两项辅助验收任务。

## v0.19.0 · Bulk document migration · 批量文档迁移

- Added a collection-scoped DOCX batch behind Import article, with local bounded conversion, cancellation and saved review. Each draft or article update requires confirmation. [DOCX migration guide](docs/docx-migration.md)
- 在导入文章中新增按知识库隔离的 DOCX 批次，支持本机限额转换、取消及保存审核进度。创建草稿或更新文章均需逐项确认。[DOCX 迁移指南](docs/docx-migration.zh-CN.md)
- The document batch extracts editable PDF text with page references. Optional local OCR reads scan pages, and Import review flags missing or uncertain content before confirmation. [PDF migration guide](docs/pdf-migration.md)
- 文档批次可提取带页码的可编辑 PDF 文本。可选的本机 OCR 用于扫描页，导入审核会在确认前提示缺失或不确定的内容。[PDF 迁移指南](docs/pdf-migration.zh-CN.md)
- Moved Settings next to Catalog in the workspace navigation.
- 工作区导航中的“设置”已移到“目录”旁边。
- The verification runner exports a timestamped ZIP with both reports and the console log. On Windows, DOCX staging and verification fixture cleanup support long paths.
- 验证运行器会导出带时间戳的 ZIP，其中包含两份报告和控制台日志。在 Windows 上，DOCX 暂存和测试文件清理支持长路径。

## v0.18.0 · Stable release · 稳定版

- Simplified workspace navigation around the collection name, Catalog, Create, Search, and Settings. A local launch can reopen the last collection, and each open collection keeps its own workspace and drafts.
- Added collection settings with before-and-after previews, verified collection backups, and restoration into a new folder selected on the host.
- Added an optional supervised launcher for stable updates, verified restart and browser reconnection, and application rollback. The launcher uses shorter staged checkout paths on Windows.
- Added a local recovery download for unsaved Markdown and edited fields when draft storage fails or the editor form is stale. Saving remains explicit and revision checks still apply.
- Existing v0.17.0 collections open without a required migration. Preserve the existing launch configuration and verify a backup before upgrading. See the [Windows upgrade and rollback guide](docs/upgrade-v0.18-windows.md).

### 简体中文

- 工作区导航以知识库名称、目录、新建、搜索和设置为中心。本机启动可以重新打开上次使用的知识库。各已打开的知识库保留独立工作区和草稿。
- 新增知识库设置的前后值预览、可验证的知识库备份，以及在主机上选择父文件夹并恢复到新文件夹的流程。
- 新增可选的受监控启动器，支持稳定版更新、验证重启和浏览器重连，以及应用回滚。在 Windows 上使用更短的暂存工作副本路径。
- 草稿存储失败或编辑表单过期时，可将未保存的 Markdown 和已更改字段下载到本机。保存仍需显式操作，修订检查仍然有效。
- 现有 v0.17.0 知识库可直接打开，无需迁移。升级前请保留现有启动配置并验证备份。参阅 [Windows 升级与回滚指南](docs/upgrade-v0.18-windows.zh-CN.md)。

## v0.18.0-rc.3 · 候选版

- Download a local recovery copy of the live Markdown and edited fields when the browser cannot store the draft or the saved revision or editor form is stale.
- Open the latest editor in a separate tab to review the saved article. Saving remains explicit and the existing revision checks still apply. RC2 assisted results carry forward for the unchanged workflows.

### 简体中文

- 浏览器无法存储草稿、已保存修订版发生变化或编辑表单过期时，可以下载当前 Markdown 和已修改字段的本机恢复副本。
- 可在单独的标签页打开最新编辑器，核对已保存的文章。保存仍需显式操作，并继续执行现有修订检查。未变更流程沿用 RC2 的辅助验收结果。

## v0.18.0-rc.2 · 候选版

- Simplified the workspace header to the collection name, Catalog, Create, Search, and Settings. Local launches without a collection reopen the last available selection or show the collection manager.
- Grouped collection settings by task and added before-and-after previews with explanations. The collection configuration and reserved article IDs retain their existing format.
- Added host-side backup and parent-folder selectors. Restoration previews show exactly where KB Forge will create the new collection folder.
- Fixed supervised update preparation for long Windows paths with shorter staged checkout paths and separate Git worktree registration and checkout. The isolated acceptance rehearsal uses a nested path containing spaces.
- Focused assisted acceptance on navigation, settings and restoration, and verified update reconnection. v0.17.0 remains the stable release.

### 简体中文

- 将工作区页眉简化为知识库名称、目录、新建、搜索和设置。本机启动时若未指定知识库，会打开上次使用且仍可访问的知识库，或显示知识库管理器。
- 按任务组织知识库设置，预览时显示修改前后的值及其影响。知识库配置和已保留文章编号继续使用原有格式。
- 增加主机端备份文件与目标父文件夹选择器。恢复预览会显示新建知识库文件夹的确切位置。
- 缩短暂存工作副本的路径，并分开注册 Git 工作树与检出，修复 Windows 长路径下受监控更新的准备问题。隔离验收演练使用含空格的多层目录。
- 辅助验收聚焦导航、设置与恢复，以及更新重连。稳定版仍为 v0.17.0。

## v0.18.0-rc.1 · 候选版

- Added a local collection manager for creating, opening, and switching collections, reviewing settings, and backing up or restoring a collection. The workspace footer shows the app version and links to GitHub.
- Advanced collection settings preview their effect on existing articles before applying changes to languages, templates, metadata, review defaults, publication destinations and policy, and branding.
- The optional local launcher can install stable updates, verify every open collection at its existing address, reconnect the browser, and restore the previous application version if startup fails.
- Moved Previous, Next, and Review results into the assisted acceptance panel’s persistent footer.
- Added targeted assisted checks for switching collections, reviewing settings and backups, and rehearsing an isolated application update.
- Made the unsafe ZIP fixture portable and added browser timing evidence for publication preflight and diagram preview. Hosted verification retains synthetic reports even when regressions fail.
- The first PDF-enabled publication preflight can be slow while variable fonts are registered. In the hosted Intel macOS check, two registrations accounted for about 106 seconds of a 108-second cold preflight. The warm preflight took about 2.4 seconds. Reducing the first-use font cost remains an optimization opportunity.

### 简体中文

- 新增本机知识库管理器，可创建、打开和切换知识库，预览设置，以及备份或恢复知识库。工作区页脚显示版本并链接至 GitHub。
- 高级设置支持语言、模板、元数据、复审默认值、发布目标和策略及品牌样式，并在应用前预览对现有文章的影响。
- 可选本机启动器支持安装稳定版更新，在原地址逐一验证打开的知识库，通过后重连浏览器，并在启动失败时恢复上一应用版本。
- 将辅助验收面板中的上一项、下一项和查看结果移至固定页脚。
- 新增知识库切换、设置与备份以及隔离更新演练的定向辅助验收任务。
- 修正不安全 ZIP 测试样本的跨平台行为，并为发布前检查和图表预览增加浏览器计时诊断。即使回归测试失败，托管验证也会保留虚构数据测试报告。
- 启用 PDF 后，首次发布前检查可能因注册可变字体而较慢。Intel macOS 托管检查中，首次检查约耗时 108 秒，其中两次字体注册约占 106 秒。字体已注册后的检查约耗时 2.4 秒。后续可优化首次使用字体的开销。

## v0.17.0 · 稳定版

- Added a maintenance dashboard for validation, reviews, ownership, translation coverage, backups, and publication status. Review records can be saved independently of content revisions.
- Compare and restore article revisions and preview scoped bulk metadata edits. Recovery snapshots and stale-preview checks protect article changes.
- Preflight, publish, and roll back complete site releases from the workspace. Collection policy can warn about or block unmet review and translation requirements.
- Refined the catalog, article editor, and import proposals. The editor keeps revision details in the sidebar, and generated PDF covers label the revision in the article’s language.
- Included an optional graphical acceptance runner for disposable test collections, with a live log, adjustable split view, and one evidence ZIP. Terminal and CI modes remain available.
- Existing v0.16.0 collections open without a required migration. Use the [Windows upgrade and rollback guide](docs/upgrade-v0.17-windows.md) to upgrade production. Restart the workspace manually after installing the update.

### 简体中文

- 新增维护主页，集中查看校验、复审、负责人、译文覆盖、备份及发布状态。复审记录可独立保存，无需增加内容修订号。
- 支持比较和恢复文章修订，并预览指定范围内的批量元数据编辑。恢复快照和过期预览检查可保护文章更改。
- 在工作区运行发布前检查、发布完整站点版本并回滚。可按知识库策略对复审和译文问题发出警告或阻止发布。
- 改进目录、文章编辑器及导入方案。修订详情位于编辑器侧栏，生成的 PDF 封面按文章语言显示修订号。
- 提供可选的图形验收工具，使用可丢弃的测试知识库，支持实时日志、可调整的分屏及单份报告 ZIP。继续支持终端和持续集成模式。
- 现有 v0.16.0 知识库可直接打开，无需迁移。生产升级请参阅 [Windows 升级与回滚指南](docs/upgrade-v0.17-windows.zh-CN.md)。安装更新后需手动重启工作区。

## v0.17.0-rc.4 · 候选版

- Moved optional revision notes and change attribution into the editor sidebar. The note supports multiple lines.
- The graphical acceptance runner follows live results while the reader is at the bottom, shows workspace preparation status, and offers an adjustable split view and a separate-window mode.
- Feedback ZIPs include the candidate version, operating system, and a unique export timestamp in their filenames. Assisted review focuses on the editor and runner changes.

### 简体中文

- 将可选的修订备注和修改人移至编辑器侧边栏。修订备注支持多行输入。
- 图形验收工具在阅读位置处于底部时跟随最新结果，显示工作区准备状态，并提供可调整大小的分屏视图和独立窗口模式。
- 反馈 ZIP 文件名包含候选版版本号、操作系统以及可区分的导出时间信息。辅助验收只检查编辑器和验收工具的本次变更。

## v0.17.0-rc.3 · 候选版

- Read UTF-8 collection data explicitly and resolve Windows diagram settings from `LOCALAPPDATA` before looking for a home directory.
- Keep Save changes in the editor toolbar. Open Revision details below it to add a note and attribution. Bulk field controls now describe the action they perform.
- Label the revision number on generated PDF covers in the article’s language.
- Added a graphical acceptance runner with live automated results, focused assisted tasks, saved progress, screenshot attachments, and one combined feedback ZIP. Terminal and CI modes remain available.
- Added Windows, macOS, and Linux CI coverage. This is a prerelease for Phase 2 acceptance.

### 简体中文

- 明确按 UTF-8 读取知识库数据。Windows 优先使用 `LOCALAPPDATA` 查找图示设置，仅在必要时查找用户主目录。
- 编辑器工具栏保留保存按钮。打开下方的修订详情可填写备注和修改人。批量编辑控件明确说明所选字段将如何更改。
- 生成的 PDF 封面按文章语言显示修订号标签。
- 新增图形化验收工具，提供实时自动测试结果、简短的辅助任务、进度保存、截图附件和综合反馈 ZIP。继续支持终端和持续集成模式。
- 新增 Windows、macOS 和 Linux 持续集成测试。本版本用于第二阶段验收。

## v0.17.0-rc.2 (candidate) · 候选版

- Reorganized the workspace around finding articles, addressing overdue work, and managing releases. Browse, configurable Table, and Maintenance views retain their settings per collection.
- Unified metadata controls across editing, importing, and bulk updates. Stale bulk previews keep their proposed changes, and strong import matches preselect an update target with evidence.
- Moved revision notes next to Save and added a dated history timeline, clearer review deadlines, compact download actions, and contextual release rollback.
- Added automated functional and assisted usability acceptance with exportable reports. Manual application restart remains in place.

### 简体中文

- 围绕查找文章、处理待办和管理发布重组工作区。浏览、可配置表格与维护视图分别按知识库保存设置。
- 统一编辑、导入和批量更新的元数据控件。批量预览过期后保留拟议更改，导入强匹配时会预选更新目标并显示依据。
- 将修订备注移到保存按钮旁，增加按时间排列的历史，明确复审时限，并简化下载与回滚操作。
- 增加自动功能验收、辅助可用性验收及可导出报告。应用更新后仍需手动重启。

## v0.17.0-rc.1

- Open linked maintenance counts for lifecycle, owners, language coverage, review dates, outdated translations, and validation. Record reviews separately from substantive revisions.
- Compare Markdown, metadata, and assets in revision history and restore editions as new revisions. Complete backups carry history and Trash.
- Preview and confirm scoped bulk metadata edits in the catalog. Reject stale previews.
- Preflight and activate verified HTML, optional PDF and API releases. Configure review policies and roll back to a complete release.
- Roll back interrupted bulk edits and revision restorations with a collection-local recovery record.
- Stable application updates continue to require a manual restart. See the [Windows and Linux acceptance guide](docs/acceptance-v0.17.md).

### 简体中文

- 从维护主页按生命周期、负责人、语言覆盖率、复审日期、过时译文及校验结果打开筛选视图。复审记录与实质性修订分开处理。
- 比较历史 Markdown、元数据和资源，将恢复的版本保存为新修订。完整备份包含历史和回收站。
- 从目录预览并确认指定范围的批量元数据编辑。拒绝过期预览。
- 检查并启用验证通过的 HTML、可选 PDF 和 API 发布。可配置复审策略，并回滚至完整的发布版本。
- 使用知识库内的恢复记录回滚中断的批量编辑或修订恢复。
- 应用在安装稳定版更新后仍需手动重启。参见 [Windows 和 Linux 验收指南](docs/acceptance-v0.17.zh-CN.md)。

## v0.16.0

- Preview and validate Markdown and ZIP imports before reserving an ID. Update existing articles with stale-preview protection and recoverable snapshots.
- Retire, reassign, trash, restore, and permanently delete articles while retaining ID reservations. Use article action menus and explicit confirmations.
- Keep catalog filters, sorting, grouping, and view preferences per collection. Apply coordinated workspace, HTML, and PDF theme colors.
- Open Tools on the homepage for Trash, diagram diagnostics, and one authoring specification download with a choice of English or Simplified Chinese.
- Explain when the saved article changed after preview and show that the stale import made no changes. The updater selects stable Git tags and requires a manual restart after installation.
- Use the bundled Chinese font in the example collection for portable PDF export, including on Linux. HTML remains available without optional font tools.

### 简体中文

- 在保留编号前预览并校验 Markdown 和 ZIP 导入。更新已有文章时检查预览是否已过期，并保留可恢复快照。
- 支持停用文章、重新分配编号、移至回收站、恢复及永久删除，并保留编号记录。文章管理提供操作菜单及明确的确认控件。
- 按知识库保存目录的筛选、排序、分组和视图设置。工作区、HTML 和 PDF 使用协调的主题配色。
- 在主页工具菜单中进入回收站、检查图示依赖，或选择英文、简体中文并下载编写规范。
- 明确提示已保存的文章在预览后发生变化，并说明过期导入没有应用任何更改。更新器只选择 Git 稳定标签，安装后需要手动重启。
- 示例知识库使用随附的中文字体，在包括 Linux 在内的系统上生成可移植 PDF。缺少可选字体工具时仍可使用 HTML。

## v0.16.0-rc.2

- Align confirmation controls with their labels and distinguish duplicate overrides and destructive actions. Use accessible action menus in articles and Trash.
- Review a proposed ID, revision, status, and before-and-after changes near the import actions. Recommend updates when an article ID matches and require a fresh preview when settings or the saved article change.
- Remember catalog search, filters, sort, grouping and view separately for each collection. Add a reset action.
- Apply collection colors to workspace controls and publish coordinated HTML and paper palettes with contrasting text.

### 简体中文

- 对齐确认复选框与标签，区分重复导入和破坏性操作，并为文章及回收站添加可访问的操作菜单。
- 在导入操作附近显示建议编号、修订号、状态和变更对比。源编号匹配时建议更新文章。设置或已保存文章变更时要求重新预览。
- 按知识库记住目录的搜索、筛选、排序、分组和视图，并提供重置操作。
- 在工作区控件中应用知识库颜色，使 HTML 和纸面版式协调，并保持文字对比度。

## v0.16.0-rc.1

- Preview Markdown and ZIP imports in the workspace and CLI. Allocate IDs on confirmation, flag duplicates, and keep a portable snapshot before updating an article.
- Retire articles, recover them from Trash, or preview assigning the next ID. Download a collection-specific authoring specification and diagnose local diagram readiness.

### 简体中文

- 在工作区和命令行中预览 Markdown 与 ZIP 导入。确认时分配编号，提示可能的重复项，并在更新文章前保留可迁移的快照。
- 停用文章、从回收站恢复，或预览分配下一个编号。支持下载知识库专用的编写规范，以及检查本机图示渲染环境。
- 若版本或资源在导入预览后发生变化，拒绝过期确认。替换前核对恢复快照。
- 更新器仅提供 Git 稳定标签，确认前提示依赖或标准变化。本候选版仍需手动重启。

## v0.15.0

- Render Mermaid diagrams and sanitized SVG illustrations in Split, Preview, saved articles, static sites, and branded PDFs. HTML keeps vector quality and PDFs use high-resolution images.
- Add a Mermaid insertion button, SVG uploads and drag-and-drop, and diagram examples in the Markdown guide. Portable packages and backups preserve the original Mermaid and SVG sources.
- Install the pinned [offline diagram renderer](docs/standard.md#install-offline-rendering-support) to render Mermaid and include SVGs in branded PDFs.

### 简体中文

- 分屏、预览、已保存文章、静态站点和品牌 PDF 支持渲染 Mermaid 图和经过安全处理的 SVG 插图。HTML 保留矢量质量，PDF 使用高分辨率图像。
- 新增 Mermaid 插入按钮、SVG 上传和拖放功能，以及 Markdown 指南中的绘图示例。文章包和备份保留 Mermaid 和 SVG 的原始内容。
- 安装固定版本的[离线渲染依赖](docs/standard.zh-CN.md#安装离线渲染依赖)，即可渲染 Mermaid 并在品牌 PDF 中使用 SVG。

## v0.14.2

- Match article title and section heading sizes and spacing in Preview, Split, and the saved article view.

### 简体中文

- 统一预览、分屏和已保存文章视图中的文章标题和章节标题字号及间距。

## v0.14.1

- Restore Write, Split, Preview, and formatting controls on LAN HTTP by fixing draft recovery initialization.

### 简体中文

- 修复草稿恢复初始化，在局域网 HTTP 连接中恢复编写、分屏、预览和格式工具。

## v0.14.0

- Keep the first changed save of a new draft at revision 1. No-op saves and previews preserve the revision, and translations record the authored source revision.
- Add autocomplete chips for related articles and the required single Owner field.
- Remember catalog and published site grouping per browser, including None.
- Show unsaved Markdown in the branded article layout and add a collapsible Markdown guide to the editor.

### 简体中文

- 新草稿首次保存实际改动时保留修订版 1。无改动的保存和预览不会更新修订号。译文记录已编写的源版本修订号。
- 相关文章和必填的单一负责人字段支持自动补全与可移除的选项。
- 浏览器可记住目录和发布站点的分组设置，包括不分组。
- 按品牌文章版式预览尚未保存的 Markdown，并在编辑器中提供可折叠的 Markdown 指南。

## v0.13.0

- Apply catalog grouping immediately, support a collection default, and consolidate category names with configurable aliases.
- Select categories, products, regions, countries, and tags with autocomplete and removable chips in the workspace.

### 简体中文

- 更改目录分组立即生效，支持设置知识库的默认分组，并通过可配置别名统一类别名称。
- 在工作区中通过自动补全选择类别、产品、地区、国家和标签，并可单独移除已选值。

## v0.12.0

- Include an opt-in JSON API for published documentation, with edition hashes for incremental ingest.
- Group the workspace catalog and published site by category, product, language, and other metadata.
- Export Markdown editions and images as ZIP packages, with optional branded PDFs in the same download.

### 简体中文

- 支持为已发布文档生成可选 JSON API，并提供版本哈希以进行增量摄取。
- 工作区目录及发布站点支持按类别、产品、语言等元数据分组。
- 支持将 Markdown 版本和图片导出为 ZIP 文章包，并可在同一个 ZIP 中附带带品牌样式的 PDF。

## v0.11.0

- Preview and apply collection-wide changes to the article ID prefix and digit count, preserving numeric values and old reservations.
- Share published HTML, search, and PDFs on an explicitly selected network address through a read-only listener. Local authoring continues on loopback.
- Enable the full workspace on one explicitly selected LAN address with anonymous HTTP for an access-controlled test network.
- Inspect operating system interface addresses and masks, and check local HTTP health with the network status command.
- Serve the active managed publication through a same-host HTTPS reverse proxy with proxy-managed authentication.
- Require patched minimum versions of pypdf and fonttools for optional PDF support.
- Restore Python 3.11 compatibility in article ID allocation.

### 简体中文

- 可预览并应用整个知识库的文章编号前缀及位数变更，同时保留编号数值和旧编号的保留记录。
- 通过显式选定网络地址上的只读服务共享已发布的 HTML、搜索和 PDF。本机编写工作区继续使用回环地址。
- 可在访问受控的测试网络中，通过一个明确选定的局域网地址以匿名 HTTP 提供完整工作区。
- 使用网络状态命令查看操作系统提供的接口地址和掩码，并检查本机 HTTP 服务。
- 通过同一主机上的 HTTPS 反向代理提供当前发布版本，由代理管理用户认证。
- 可选 PDF 功能要求使用已修复相关安全问题的 pypdf 和 fonttools 最低版本。
- 恢复文章编号分配对 Python 3.11 的兼容性。

## v0.10.0

- Keep browser-local recovery copies of unsaved Markdown and metadata. Review older copies when the saved edition has changed.
- Preserve Markdown whitespace when saving or renumbering an article.
- Filter validation findings by severity, open affected articles directly, and flag references to retired editions.
- Set alternative text and width before inserting an existing attachment.

### 简体中文

- 在浏览器中保留未保存的 Markdown 和元数据恢复副本。已保存版本发生变化时，可查看旧副本。
- 保存文章或重新编号时保留 Markdown 空白。
- 按严重程度筛选校验结果，直接打开受影响的文章，并提示复审指向已停用版本的引用。
- 插入已有附件之前，可设置替代文字和宽度。

## v0.9.1

- Give catalog titles more room, keep short column values on one line, and make the table scroll horizontally on narrow screens.

### 简体中文

- 为目录中的文章标题留出更多空间，避免较短的字段值换行，并支持在窄屏上横向滚动表格。

## v0.9.0

- Export all published editions as branded PDFs in one folder with `--export-pdfs`.
- Sort the catalog by article number, title, last update, or next review.
- Open saved articles in a new tab and keep drafts in the editor when a save fails.
- Reuse images from the editor drawer and set widths in pixels or percentages.
- Show configuration paths and syntax locations in startup errors, with a hint for trailing commas.

### 简体中文

- 使用 `--export-pdfs` 将所有已发布版本导出为带品牌样式的 PDF，并集中存放在一个文件夹中。
- 目录支持按文章编号、标题、最近更新或下次复审日期排序。
- 在新标签页中打开已保存的文章，保存失败时在编辑器中保留草稿。
- 可从编辑器的图片面板复用图片，并用像素或百分比设置宽度。
- 启动报错会显示配置文件路径和语法错误位置，并提示如何修复尾随逗号。

## v0.8.1

- Match the HTML background colors for fenced text and blockquotes in PDFs.

### 简体中文

- 使 PDF 中围栏文本和引用块的底色分别与 HTML 保持一致。

## v0.8.0

- Group core fields on the New article screen and make additional details and custom metadata collapsible.
- Render Markdown task items with checkboxes in HTML and PDF, and use monospace for fenced text in HTML.
- Bundle Noto Sans Symbols 2 as the final PDF font fallback.
- Open branded PDFs in a new tab and suggest `<id> <title>.pdf` for downloads. Print from a PDF viewer.

### 简体中文

- 在新建文章页面集中显示核心字段，并支持折叠其他详细信息和自定义元数据。
- 在 HTML 和 PDF 中用复选框显示 Markdown 任务项，并在 HTML 中以等宽字体显示围栏文本。
- 内置 Noto Sans Symbols 2 作为 PDF 的最后回退字体。
- 在新标签页中打开品牌 PDF，下载时建议使用 `<编号> <标题>.pdf` 作为文件名。可通过 PDF 查看器打印。

## v0.7.0

- Redesign the article editor with a larger writing area, formatting controls, Write, Split, and Preview views, and a collapsible sidebar for article details, classification, and images.
- Show unsaved changes and support saving with Ctrl+S or ⌘S.
- Define custom string, integer, and boolean fields in `kbforge.yaml`. New editions can use configured defaults, and the validator checks stored values against their declared types.

### 简体中文

- 重新设计文章编辑器，扩大编写区域，提供格式工具以及编写、分屏和预览视图，并将文章详情、分类和图片放入可折叠的侧栏。
- 显示未保存的更改，并支持使用 Ctrl+S 或 ⌘S 保存。
- 在 `kbforge.yaml` 中定义字符串、整数和布尔类型的自定义字段。新建版本可使用默认值，校验器会检查已保存的值是否符合所声明的类型。

## v0.6.0

- Add article body search to the workspace and offline search to the redesigned exported site.
- Distinguish fenced text and code in PDFs with shaded, padded blocks that preserve indentation.
- Use static or variable TrueType families with real PDF weights, Markdown emphasis, multilingual fallback, and offline web font assets.
- Include optional Noto Sans CJK SC and Source Code Pro fonts with their license notices, and apply workspace branding to exported site navigation and homepages.
- Highlight the existing Updates link when a fast-forward app update is available.
- Document collection renaming and scheduled backups on Windows, macOS, and Linux.

### 简体中文

- 工作区支持搜索文章正文，重新设计的导出站点支持离线搜索。
- PDF 中的围栏文本和代码块带有底色和内边距，并保留缩进。
- 支持静态或可变 TrueType 字体族、PDF 字重、Markdown 强调、多语言回退和离线网页字体资源。
- 提供可选的 Noto Sans CJK SC 和 Source Code Pro 字体及许可证，并将工作区品牌样式应用于导出站点首页和导航。
- 有可快进应用的更新时，突出显示导航栏中已有的更新入口。
- 记录知识库重命名及 Windows、macOS 和 Linux 上的定时备份方法。

## v0.5.0

- Use `--export-site` to export a static site with branded PDFs and download links. The HTML and PDF for each edition sit side by side under `articles/<id>/`. Add `--html-only` for HTML-only output.
- Paginated PDFs render Markdown pipe tables with repeated headers on later pages.
- Publish versioned site releases to named filesystem destinations, preview edition changes, roll back, and copy the live snapshot for offline use.
- Clone editable sites and merge pushes from several editors. Automatically reassign independently allocated duplicate IDs and report conflicting file edits.
- Include a portable site manifest and show recent new and updated editions on published homepages.
- Schedule verified collection backups in the running app or through an operating system task.
- Document OneDrive and SharePoint distribution and show the fictional example collection in the READMEs.

### 简体中文

- 使用 `--export-site` 导出静态站点及品牌 PDF，页面均提供下载链接。同一语言版本的 HTML 和 PDF 并排保存在 `articles/<id>/` 下。添加 `--html-only` 可仅导出 HTML。
- 分页 PDF 支持使用竖线编写的 Markdown 表格，并在续页重复显示表头。
- 可预览文章版本变更，将站点版本发布到具名的文件系统目标，执行回滚，并复制当前发布快照以供离线阅读。
- 可克隆可编辑站点并合并多位编辑人员的推送。自动为独立分配的重复编号重新编号，并报告有冲突的文件修改。
- 导出站点时生成可移植的清单，并在发布首页显示近期新发布或更新的文章。
- 可通过运行中的应用或操作系统计划任务定时创建经过校验的知识库备份。
- 记录通过 OneDrive 与 SharePoint 分发站点的方法，并在两个 README 中加入虚构知识库的应用截图。

## v0.4.0

- Back up one or several complete collections to a verified ZIP.
- Update a Git checkout from the CLI or the app while preserving local collection folders.
- Use the taller editor to select, drop, or paste images and attach them in batches with optional display widths.
- Shade blockquotes, align images inside list items, keep headings with the start of their content, and use a configurable 11-point default body size in paginated PDFs.

### 简体中文

- 将一个或多个完整知识库备份到经过校验的 ZIP 文件。
- 可通过命令行或应用更新 Git 工作副本，并保留本地知识库目录。
- 在更高的编辑区中选择、拖入或粘贴图片，支持批量添加并设置显示宽度。
- 分页 PDF 为引用添加底色，对齐列表中的图片，让标题与正文开头同页，并采用可配置的默认 11 磅正文字号。

## v0.3.0

- Import article packages with Markdown editions and shared images. Validate against the destination collection and reserve the imported ID.
- Preview article ID migrations and apply them with an explicit `--force` flag. Preserve old ID reservations and update collection references.
- Choose separate cover artwork for browser articles and static HTML exports.
- Apply the workspace accent color to buttons and links.
- Display optional article authors in HTML and PDF.
- Preview and apply named collection-wide standards migrations, starting with author backfill.

### 简体中文

- 导入含 Markdown 文章版本和共享图片的文章包。根据目标知识库校验并登记导入的编号。
- 支持预览文章编号迁移，并通过 `--force` 明确执行。保留旧编号并更新知识库内的引用。
- 可为浏览器文章和静态 HTML 导出单独配置封面图。
- 工作区强调色现可应用于按钮和链接。
- 在 HTML 和 PDF 中显示可选的文章作者。
- 预览并执行具名的知识库批量标准迁移，首项迁移支持补填作者。

## v0.1.0

- Create a blank collection with configurable numbering and a generic template.
- Attach images at the editor cursor while retaining unsaved changes.
- Export published editions as a portable static HTML site.
- Includes branded PDF publishing, theme ZIP transfer, and fast-forward Git updates.

### 简体中文

- 创建空白知识库，支持自定义编号和通用模板。
- 在光标处插入图片，同时保留未保存的更改。
- 将已发布的文章版本导出为可迁移的静态 HTML 站点。
- 包含品牌 PDF 发布、主题 ZIP 导入导出，以及 Git 快进更新。
