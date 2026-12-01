# 已发布文档 API

[English](api.md) · 简体中文

可用此只读 JSON API 将 KB Forge 的已发布文章摄取到 AI 助手、建立搜索索引，或统计语言和类别覆盖范围。导出结果为每个已发布的语言版本提供一份文档，并提供目录供客户端查找和更新这些文档。

## 启用 API

使用 `--export-site`、`--publish-site` 或 `--push-site` 时加上 `--include-api`。托管发布每次需要提供 API 时都应加上该参数。KB Forge 只读服务从当前活动版本提供 API 文件。静态站点主机可在导出站点根路径下提供这些文件，本地脚本也可直接读取磁盘上的文件。如果发布内容和目录无需 PDF 链接，请加上 `--html-only`。

### 在 Windows 上快速测试

在 KB Forge 代码目录中执行以下命令。命令会使用内置示例，在临时目录生成一个新导出。请先按[快速入门](../README.zh-CN.md#快速入门)安装 Python 和 Pandoc。示例使用发布字体，因此命令会安装可选的网络与 PDF 依赖。

```powershell
py -3.13 -m pip install -r requirements-network.txt -r requirements-pdf.txt
$site = Join-Path $env:TEMP "kbforge-api-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
py -3.13 -m kbforge .\example --export-site --html-only --include-api --output "$site"
py -3.13 -m kbforge network serve --mode server --host 127.0.0.1 --port 8776 --site "$site" --allow-anonymous-read
```

在第二个 PowerShell 窗口中获取目录和英文示例文章版本。

```powershell
$base = 'http://127.0.0.1:8776/'
$catalog = Invoke-RestMethod ($base + 'api/v1/catalog.json')
$catalog.version
$edition = $catalog.articles | Where-Object { $_.id -eq 'FIELD-000001' -and $_.language -eq 'en-US' } | Select-Object -First 1
$article = Invoke-RestMethod ($base + $edition.document)
$article | Select-Object id, language, title, text | Format-List
```

应看到 API 目录版本 `1`、`FIELD-000001` 的英文标题和渲染后的正文。示例草稿 `/api/v1/articles/FIELD-000004/en-US.json` 应返回 HTTP 404。打开首页，试用**分组方式 → 类别**。本机测试通过后，可按[局域网部署步骤](network.zh-CN.md#局域网快速入门)从第二台电脑测试。

## 端点与字段

| 端点 | 响应 |
| --- | --- |
| `GET /api/v1/catalog.json` | 对象包含 `version`、`articles` 数组，以及托管发布可用的 `release_id`。数组中的每一项对应一个已发布的文章版本。 |
| `GET /api/v1/articles/<id>/<language>.json` | 返回一个已发布版本的元数据和 `text`。请使用目录项中的 `document` 值作为请求路径。 |
| 对任一端点发送 `HEAD` | KB Forge 只读服务返回响应标头。 |

目录项与其文档中的版本字段如下。路径相对于**站点根目录**，请以只读服务网址或静态发布站点的根路径为基准解析。

| 字段 | 含义 |
| --- | --- |
| `id`、`language` | 文章编号和版本语言，共同标识一个版本。 |
| `title`、`revision` | 发布标题及知识库记录的修订号。 |
| `groups` | 包含 `categories`、`products`、`type`、`language`、`tags`、`regions` 和 `countries`。每个字段都是字符串数组，可以有多个值或为空。 |
| `description`、`updated_on` | 可选的摘要与更新日期。 |
| `html`、`pdf` | 发布页面和生成时提供的带品牌样式 PDF 链接。两种链接均可用作引用。 |
| `document`、`sha256` | 目录专用字段。JSON 路径及该文档 UTF-8 响应原始字节的 SHA-256 小写哈希。 |
| `text` | 文档专用字段。已渲染文章正文的纯文本，包含图片说明。 |

API 包含已发布版本及一部分发布元数据，省略草稿、已停用版本和私有编写字段。需要可编辑源文件及图片时，请使用 [Markdown 文章包导出](../README.zh-CN.md#导出-markdown-文章包)。

## 增量摄取

1. 获取目录并检查 `version`。本地以 `(id, language)` 作为记录键。
2. 获取每个新键或 `sha256` 已变化键对应的文档。解析 JSON 并索引 `text` 前，先核对响应字节的哈希是否与目录一致。
3. 如果哈希不符或文档已不存在，刷新目录后重试。托管发布可能在请求目录和文档之间切换。同步未完成时，保留上一次完整索引。
4. 完整同步后，删除新目录中已不存在的键。文章重新编号会表现为删除旧键并新增键。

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
