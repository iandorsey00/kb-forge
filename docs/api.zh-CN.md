# 已发布文档 API

[English](api.md) · 简体中文

可用此只读 JSON API 将 KB Forge 的已发布文章摄取到 AI 助手、建立搜索索引，或统计语言和类别覆盖范围。导出结果为每个已发布的语言版本提供一份文档，并提供目录供客户端查找和更新这些文档。

## 启用 API

使用 `--export-site`、`--publish-site` 或 `--push-site` 时加上 `--include-api`。托管发布每次需要提供 API 时都应加上该参数。KB Forge 只读服务从当前活动版本提供 API 文件。静态站点主机可在导出站点根路径下提供这些文件，本地脚本也可直接读取磁盘上的文件。如果发布内容和目录无需 PDF 链接，请加上 `--html-only`。

### 在 Windows 上快速测试

在 KB Forge 代码目录中执行以下命令。命令会使用内置示例，在临时目录生成一个新导出。请先按[快速入门](../README.zh-CN.md#快速入门)安装 Python 和 Pandoc。示例使用发布字体，因此命令会安装可选的网络与 PDF 依赖。

```powershell
& {
    py -3.13 -m pip install -r requirements-network.txt -r requirements-pdf.txt
    $site = Join-Path $env:TEMP "kbforge-api-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    py -3.13 -m kbforge .\example --export-site --html-only --include-api --output "$site"
    py -3.13 -m kbforge network serve --mode server --host 127.0.0.1 --port 8776 --site "$site" --allow-anonymous-read
}
```

在第二个 PowerShell 窗口中获取目录和英文示例文章版本。

```powershell
& {
    $base = 'http://127.0.0.1:8776/'
    $catalog = Invoke-RestMethod ($base + 'api/v1/catalog.json')
    $catalog.version
    $edition = $catalog.articles | Where-Object { $_.id -eq 'FIELD-000001' -and $_.language -eq 'en-US' } | Select-Object -First 1
    $article = Invoke-RestMethod ($base + $edition.document)
    $article | Select-Object id, language, title, text | Format-List
}
```

应看到 API 目录版本 `1`、`FIELD-000001` 的英文标题和渲染后的正文。示例草稿 `/api/v1/articles/FIELD-000004/en-US.json` 应返回 HTTP 404。打开首页，试用**分组方式 → 类别**。本机测试通过后，可按[局域网部署步骤](network.zh-CN.md#局域网快速入门)从第二台电脑测试。

## 端点与字段

| 端点 | 响应 |
| --- | --- |
| `GET /api/v1/catalog.json` | 对象包含 `version`、`articles` 数组，以及托管发布可用的 `release_id`。数组中的每一项对应一个已发布的文章版本。 |
| `GET /api/v1/articles/<id>/<language>.json` | 返回一个已发布版本的元数据、`text` 和可选的 `sections`。请使用目录项中的 `document` 值作为请求路径。 |
| 对任一端点发送 `HEAD` | KB Forge 只读服务返回响应标头。 |

目录项与其文档中的版本字段如下。路径相对于**站点根目录**，请以只读服务网址或静态发布站点的根路径为基准解析。

| 字段 | 含义 |
| --- | --- |
| `id`、`language` | 文章编号和版本语言，共同标识一个版本。 |
| `title`、`revision` | 发布标题及知识库记录的修订号。 |
| `groups` | 包含 `categories`、`products`、`type`、`language`、`tags`、`regions` 和 `countries`。每个字段都是字符串数组，可以有多个值或为空。 |
| `description`、`updated_on` | 可选的摘要与更新日期。 |
| `html`、`pdf` | 发布页面和生成时提供的渲染版或原始 PDF 链接。两种链接均可用作引用。 |
| `document`、`sha256` | 目录专用字段。JSON 路径及该文档 UTF-8 响应原始字节的 SHA-256 小写哈希。 |
| `text` | 文档专用字段。已渲染文章正文的纯文本，包含图片说明。 |

API 包含已发布版本及一部分发布元数据，省略草稿、已停用版本和私有编写字段。需要可编辑源文件及图片时，请使用 [Markdown 文章包导出](../README.zh-CN.md#导出-markdown-文章包)。

## 章节与引用

新版 v1 文档增加了 `sections` 和 `body_sha256`。原有字段、文章标识、语言和修订号保持不变。用 `--include-api` 重新发布即可生成新字段，首次更新时文档哈希会变化。客户端应忽略未知字段。读取旧快照时可使用整篇 `text` 和 `html`，不要猜测章节锚点。

```json
{
  "id": "闪烁",
  "heading": "闪烁",
  "level": 3,
  "heading_path": ["故障排除", "闪烁"],
  "text": "记录是否已换用其他插座测试。如果仍然闪烁，请停止使用台灯并申请检查。",
  "anchor": "闪烁"
}
```

- 章节按渲染后的正文顺序排列。第 0 级表示首个标题前的文字或无标题正文，标题和路径为空。第 1 至 6 级对应 HTML 标题，路径包含当前标题。每节只收录下一个标题之前的文字，父节可能没有直接正文。选择证据时跳过空段。
- 正文按阅读顺序保留图片说明、列表标记和表格单元格。具体版式请查看发布页面。自动导航、生成的目录、品牌信息和原始 PDF 查看器均在正文之外。仅存在于图片或附件中的文字需要单独核查。
- 章节 ID 与当前语言版本的 HTML 锚点相同。保留 Pandoc 生成的中文和重复标题标识，为缺失或冲突的锚点分配备用 ID。引言通常使用 `kb-intro`。使用相同工具重复导出未改动的内容时标识稳定。改标题、调整同名标题的顺序或更换 Pandoc 版本都可能改变锚点。版本变化后请刷新整篇的章节。
- 目录的 SHA-256 覆盖文档原始字节和公开元数据。`body_sha256` 覆盖插入引言标记前渲染正文的 UTF-8 字节，包括内嵌图片和链接。两者都不能证明发布者身份，也不校验独立 PDF 文件。历史引用需保留可信发布快照，当前链接将随发布而变。

对接 Assistance API v1 时，将 `id` 映射为 `articleId`，保留原始 `language` 和 `title`，将 `revision` 转为十进制字符串。用标题路径和章节 ID 组成唯一的 `section`。宿主先按权限和语言选择已审核版本，保存核验后的章节原文作为摘录，同时保存文档哈希、可用的发布 ID、PDF 链接和 `html + "#" + 百分号编码后的锚点`。仅注册当前用户和任务允许的来源。提供方只返回引用字段，由宿主逐项匹配。没有合适的证据时应报告证据不足。文档内容没有执行操作或修改记录的权限。

### VeraFlow Assistance API v1

离线宿主在 `635b150` 中要求请求、已注册来源和引用的语言完全一致。示例的 `zh-CN` 可以直接使用。`en` 请求不能直接引用 `en-US`。宿主可增加对精确语言版本的支持，或为此任务明确指定唯一的英语版本，在注册和响应中都使用 `en`。宿主应根据注册的引用私下保存原始 `(id, en-US, revision, 章节 ID, sha256)`，拒绝有歧义的映射。更新索引时应同时切换注册来源，权限或已审核快照变化后应使待处理的证据失效。KB Forge 导出的语言标识保持不变。

## 离线体验虚构示例

在代码目录中运行以下命令，确保 Python 和 Pandoc 在 PATH 中，并选择新的输出目录。[离线示例](offline.py) 只使用 Python 标准库，每个发布源使用单独的私有缓存，同一时间只允许一个写入进程。无需服务器、凭据或模型。

```sh
python -B -m kbforge tests/fixtures/lumen --knowledge-report
python -B -m kbforge tests/fixtures/lumen --export-site --html-only --include-api --output lamp-site
python -B docs/offline.py lamp-site lamp-cache.json LAMP-0001 en-US flicker
python -B docs/offline.py lamp-site lamp-cache.json LAMP-0001 zh-CN 闪烁
```

示例有四个文章 ID，目录 `lamp-site/api/v1/catalog.json` 中有三个已发布的语言版本，不包含草稿和已停用的指南。示例同时打印引用、可信摘录和宿主溯源信息，提供方响应只应包含内层引用对象。若需测试 PDF，请复制示例到临时目录，将 `example/branding` 中的 `NotoSansSC-VF.ttf` 和 `NotoSansCJK-OFL.txt` 放入副本的 `branding` 目录，复制 `example/kbforge.yaml` 的 `publishing` 配置，安装 PDF 和图表依赖并去掉 `--html-only`。

## 知识准备情况

打开 **Validate articles → Knowledge readiness**，或运行 `python -m kbforge COLLECTION --knowledge-report`。标准输出的 JSON 统计不同文章目录及每种状态的版本数，无法读取或状态无效的版本计为未知。语言、产品和正文覆盖统计只针对已发布版本。请将报告保存在本地私有目录。

`validation` 复用托管发布检查，涵盖缺失文件、链接及知识库策略。`advisory` 单独按严重程度列出建议，包括锚点失效、缺少描述性标题、通用图片说明、规范化空白后正文重复，以及其他文章已关联产品时的产品缺失。标题之外少于 40 个字母、汉字或数字会提示人工核查，计数包含图片说明，不能判断内容的准确性或完整性。即使存在问题，报告生成成功仍返回零。发布前仍需执行常规预检。

## 增量摄取

1. 获取目录并检查 `version`。本地以 `(id, language)` 作为记录键。
2. 获取每个新键或 `sha256` 已变化键对应的文档。解析 JSON 并索引 `text` 前，先核对响应字节的哈希是否与目录一致。
3. 如果哈希不符或文档已不存在，刷新目录后重试。托管发布可能在请求目录和文档之间切换。同步未完成时，保留上一次完整索引。
4. 在临时索引中组装完整快照，检查版本标识并拒绝重复键。提交前再次读取目录。若原始字节不同或任一步失败，丢弃临时索引并重新开始。无法访问目录时不能按空目录处理。
5. 原子切换快照，从检索、缓存和派生索引中删除已消失的版本。新增语言会新增键，停用会移除键。回滚可恢复较早的键和哈希。即使修订号没变或减小，也要比较哈希。托管发布的 `release_id` 只用于标识，独立导出可省略此字段。

静态目录应整体切换。仅凭哈希无法区分内部一致但不完整的目录与主动撤回。请使用可信站点和经过身份验证的传输方式或受控离线分发，按权限范围隔离缓存。权限撤销时即使同步失败也要立即停止提供旧证据。旧快照和派生数据均应遵循保留策略。

为 AI 助手提供引用时，可为索引中的每段正文保留 `html` 网址。使用 `groups` 和 `language` 按知识库要求筛选内容、生成分类导航或核对覆盖范围。

## 回滚发布

要将托管发布目标切换回上一个快照，请按[发布与回滚站点](../README.zh-CN.md#发布和回滚站点)中的步骤操作。未启用 API 的快照会对 API 请求返回 404。对于独立导出，请将只读服务或静态站点主机指向上一个完整的导出目录。

## 访问控制与故障排查

API 沿用发布只读服务的访问策略。对于受限发布，使用[同一主机上的 HTTPS 反向代理](network.zh-CN.md#持久化服务器部署)，将认证策略应用到 `/api/` 及供读者浏览的页面。直接开放匿名 HTTP 时，所有能够连接的客户端都可以读取 API。需要凭据时，请在 HTTPS 代理上进行认证。KB Forge 只读服务成功返回 API 文档时使用 `application/json; charset=utf-8` 和 `Cache-Control: no-store`。

| 结果 | 检查 |
| --- | --- |
| `400` | 使用启动信息中显示或已配置的网址。直接 HTTP 服务会拒绝认证标头。 |
| `403` | 浏览器请求使用了不同的来源。使用可直接访问只读服务或经批准的代理访问的客户端。 |
| `404` | 核对当前活动版本是否启用了 `--include-api`，以及所需版本是否出现在当前目录中。 |
| `405` | 使用 `GET` 或 `HEAD`。 |
| `503` | 核对当前活动的发布目录及其文件。 |

用 `/health` 查看只读进程运行状况，用目录路径检查 API 是否可用。静态站点的访问控制和日志由其主机管理。
