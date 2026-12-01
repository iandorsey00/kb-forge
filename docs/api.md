# Published documentation API

English · [简体中文](api.zh-CN.md)

Use this read-only JSON API to ingest published KB Forge articles into an AI assistant, build a search index, or report language and category coverage. The export contains one document per published language edition and a catalog clients can use to discover and update those documents.

## Enable the API

Add `--include-api` to `--export-site`, `--publish-site`, or `--push-site`. Include the flag on each managed publish that should carry the API. The KB Forge reader serves the API files from the active publication. A static host can serve the same files under the exported site's root, and local scripts can read them directly from disk. Use `--html-only` if the publication and its catalog should omit PDF links.

### Quick test on Windows

Run these commands from the KB Forge checkout. They use the bundled example and a new export in the temporary directory. Install Python and Pandoc as described in [Get started](../README.md#get-started). The example uses publication fonts, so the command installs the network and PDF dependency sets.

```powershell
py -3.13 -m pip install -r requirements-network.txt -r requirements-pdf.txt
$site = Join-Path $env:TEMP "kbforge-api-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
py -3.13 -m kbforge .\example --export-site --html-only --include-api --output "$site"
py -3.13 -m kbforge network serve --mode server --host 127.0.0.1 --port 8776 --site "$site" --allow-anonymous-read
```

In a second PowerShell window, fetch the catalog and the English demo edition.

```powershell
$base = 'http://127.0.0.1:8776/'
$catalog = Invoke-RestMethod ($base + 'api/v1/catalog.json')
$catalog.version
$edition = $catalog.articles | Where-Object { $_.id -eq 'FIELD-000001' -and $_.language -eq 'en-US' } | Select-Object -First 1
$article = Invoke-RestMethod ($base + $edition.document)
$article | Select-Object id, language, title, text | Format-List
```

Expect catalog version `1`, the title and rendered text of `FIELD-000001`, and HTTP 404 at `/api/v1/articles/FIELD-000004/en-US.json` for the demo draft. Open the homepage to try **Group by → Category**. When the host test passes, use the [LAN deployment procedure](network.md#quick-start-on-a-lan) to test from a second computer.

## Endpoints and fields

| Endpoint | Response |
| --- | --- |
| `GET /api/v1/catalog.json` | Object with `version`, an `articles` array, and an optional `release_id` for managed publications. Each array item describes one published edition. |
| `GET /api/v1/articles/<id>/<language>.json` | One published edition with its metadata and `text`. Use the catalog's `document` value as the path to request. |
| `HEAD` on either path | The KB Forge reader returns the response headers without the body. |

A catalog item and its document share the edition fields below. Paths are relative to the **site root**, so resolve them from the reader URL or static publication root.

| Field | Meaning |
| --- | --- |
| `id`, `language` | Article ID and edition language. Together they identify the edition. |
| `title`, `revision` | Published title and the revision recorded by the collection. |
| `groups` | Arrays of strings under `categories`, `products`, `type`, `language`, `tags`, `regions`, and `countries`. A field can have several values or an empty array. |
| `description`, `updated_on` | Optional summary and update date. |
| `html`, `pdf` | Links to the published page and, if generated, the branded PDF. Use either for citations. |
| `document`, `sha256` | Catalog-only fields. The JSON path and the lowercase SHA-256 hash of its exact UTF-8 response body. |
| `text` | Document-only field. Plain text from the rendered article body, with image descriptions. |

The feed includes published editions and selected publication metadata. It excludes drafts, retired editions, and private authoring fields. Use the [Markdown package export](../README.md#export-markdown-packages) when you need the editable source and images.

## Incremental ingest

1. Fetch the catalog and check `version`. Use `(id, language)` as your local record key.
2. Fetch the document for each new key or changed `sha256`. Compare the response bytes to the listed hash before decoding the JSON and indexing its `text`.
3. If a hash differs or a document has disappeared, refresh the catalog and retry. A managed release can switch between the catalog and document requests. An incomplete sync should keep the last complete index.
4. After a complete sync, remove keys absent from the new catalog. Changes of article ID appear as a removed key and a new key.

To provide citations in an AI assistant, retain the `html` URL alongside each indexed passage. Use `groups` and `language` for collection-specific filters, category navigation, or coverage checks.

## Roll back a publication

To switch a managed destination back to its previous snapshot, use the [publication rollback procedure](../README.md#publish-and-roll-back-a-site). A snapshot exported without the API returns 404 for API requests. For a standalone export, repoint the reader or static host to the previous complete export directory.

## Access and troubleshooting

The API uses the published reader's access policy. For restricted publications, use the [same-host HTTPS reverse proxy](network.md#persistent-server-deployments) and apply its authentication policy to `/api/` as well as the human-readable pages. Direct anonymous HTTP allows every reachable client to read the feed. Authenticate to the HTTPS proxy when credentials are needed. The reader serves successful API documents as `application/json; charset=utf-8` with `Cache-Control: no-store`.

| Result | Check |
| --- | --- |
| `400` | Use the printed or configured browser address. Direct HTTP rejects authentication headers. |
| `403` | A browser request supplied a different origin. Use a client that can access the reader directly or through its approved proxy. |
| `404` | Verify that the active release included `--include-api` and that the edition appears in the current catalog. |
| `405` | Use `GET` or `HEAD`. |
| `503` | Verify the active publication directory and its files. |

Check `/health` for reader process health and the catalog path for API availability. For static hosts, use the host's access rules and diagnostic logs.
