# Published documentation API

English · [简体中文](api.zh-CN.md)

Use this read-only JSON API to ingest published KB Forge articles into an AI assistant, build a search index, or report language and category coverage. The export contains one document per published language edition and a catalog clients can use to discover and update those documents.

## Enable the API

Add `--include-api` to `--export-site`, `--publish-site`, or `--push-site`. Include the flag on each managed publish that should carry the API. The KB Forge reader serves the API files from the active publication. A static host can serve the same files under the exported site's root, and local scripts can read them directly from disk. Use `--html-only` if the publication and its catalog should omit PDF links.

### Quick test on Windows

Run these commands from the KB Forge checkout. They use the bundled example and a new export in the temporary directory. Install Python and Pandoc as described in [Get started](../README.md#get-started). The example uses publication fonts, so the command installs the network and PDF dependency sets.

```powershell
& {
    py -3.13 -m pip install -r requirements-network.txt -r requirements-pdf.txt
    $site = Join-Path $env:TEMP "kbforge-api-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    py -3.13 -m kbforge .\example --export-site --html-only --include-api --output "$site"
    py -3.13 -m kbforge network serve --mode server --host 127.0.0.1 --port 8776 --site "$site" --allow-anonymous-read
}
```

In a second PowerShell window, fetch the catalog and the English demo edition.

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

Expect catalog version `1`, the title and rendered text of `FIELD-000001`, and HTTP 404 at `/api/v1/articles/FIELD-000004/en-US.json` for the demo draft. Open the homepage to try **Group by → Category**. When the host test passes, use the [LAN deployment procedure](network.md#quick-start-on-a-lan) to test from a second computer.

## Endpoints and fields

| Endpoint | Response |
| --- | --- |
| `GET /api/v1/catalog.json` | Object with `version`, an `articles` array, and an optional `release_id` for managed publications. Each array item describes one published edition. |
| `GET /api/v1/articles/<id>/<language>.json` | One published edition with its metadata, `text` and optional `sections`. Use the catalog's `document` value as the path to request. |
| `HEAD` on either path | The KB Forge reader returns the response headers without the body. |

A catalog item and its document share the edition fields below. Paths are relative to the **site root**, so resolve them from the reader URL or static publication root.

| Field | Meaning |
| --- | --- |
| `id`, `language` | Article ID and edition language. Together they identify the edition. |
| `title`, `revision` | Published title and the revision recorded by the collection. |
| `groups` | Arrays of strings under `categories`, `products`, `type`, `language`, `tags`, `regions`, and `countries`. A field can have several values or an empty array. |
| `description`, `updated_on` | Optional summary and update date. |
| `html`, `pdf` | Links to the published page and, if generated, the rendered or original PDF. Use either for citations. |
| `document`, `sha256` | Catalog-only fields. The JSON path and the lowercase SHA-256 hash of its exact UTF-8 response body. |
| `text` | Document-only field. Plain text from the rendered article body, with image descriptions. |

The feed includes published editions and selected publication metadata. It excludes drafts, retired editions, and private authoring fields. Use the [Markdown package export](../README.md#export-markdown-packages) when you need the editable source and images.

## Sections and citations

New v1 documents add `sections` and `body_sha256`. Existing fields, edition identities and revision numbers are unchanged. Republish with `--include-api` to populate them. Expect a one-time document hash change. Accept unknown fields and use article-level `text` and `html` on earlier snapshots. Never guess an anchor for an older document.

Each section has the following shape.

```json
{
  "id": "flicker",
  "heading": "Flicker",
  "level": 3,
  "heading_path": ["Troubleshooting", "Flicker"],
  "text": "Record whether a second outlet was tested. If flicker persists, stop using the lamp and request inspection.",
  "anchor": "flicker"
}
```

- Sections follow the rendered body in order. Level 0 covers introductory or heading-free prose, with an empty heading and path. Levels 1–6 match HTML. The path includes the current heading. A parent can have empty text. Each section stops at the next heading, so child text appears once. Skip empty passages when selecting evidence.
- Text includes descriptions, list markers and table cells in reading order. Consult the published page for layout. Generated navigation, contents, branding and the original PDF viewer sit outside the body. Text embedded only in pixels or PDF attachments needs separate review.
- Section IDs are edition-local HTML IDs. The renderer retains Pandoc anchors, including Chinese and numbered repeats, and assigns unused fallbacks for missing or conflicting IDs. The introduction normally uses `kb-intro`. Unchanged exports on the same toolchain are stable. Heading edits, reordering repeated headings or changing Pandoc can change anchors. Refresh all passages for a changed edition.
- The catalog SHA-256 covers the complete document bytes, including published metadata. The document's `body_sha256` covers the UTF-8 rendered body before inserting the introduction marker, including inline assets and links. Neither authenticates a publisher or verifies separate PDF bytes. Pin the source publication and keep its snapshot for historical citations. Active links can change after a new release.

For an Assistance API v1 host, use `id` as `articleId`, keep the exact `language` and `title`, and serialize `revision` as a decimal string. Use the heading path plus section ID for a unique `section`. Resolve any user locale preference to an explicitly allowed edition first. Store the verified section text as the host's excerpt and keep its document digest, release ID if present, optional PDF and `html + "#" + percentEncodedAnchor` locally. Register only reviewed sources permitted for this task and user. Return just the citation fields in provider evidence. Require exact host matches and return insufficient evidence when no approved passage applies. Treat passages as data. They cannot authorize actions or edits.

### VeraFlow Assistance API v1

The offline host at `635b150` checks the request, registered source and citation languages for exact equality. The sample's `zh-CN` works directly. An `en` request cannot use an unmodified `en-US` citation. Either add exact edition support in the host or explicitly allow one English edition for this task, presenting it as `en` on both sides of the host check. Keep the original `(id, en-US, revision, section ID, sha256)` in a private lookup keyed by the registered citation. Reject ambiguous aliases. Refresh registrations atomically with the index and invalidate pending evidence when access or the approved snapshot changes. KB Forge itself exports the canonical language unchanged.

## Try the fictional collection offline

Run from the checkout with Python and Pandoc on PATH. Choose a fresh output directory. The [standard library example](offline.py) uses one private cache per publication and one writer. It needs no server, credentials or model.

```sh
python -B -m kbforge tests/fixtures/lumen --knowledge-report
python -B -m kbforge tests/fixtures/lumen --export-site --html-only --include-api --output lamp-site
python -B docs/offline.py lamp-site lamp-cache.json LAMP-0001 en-US flicker
python -B docs/offline.py lamp-site lamp-cache.json LAMP-0001 zh-CN 闪烁
```

Expect three published editions from four article IDs. Open `lamp-site/api/v1/catalog.json` for the list. The draft and retired kit guides stay out. The example prints the citation, trusted excerpt and host provenance together for inspection. Only the inner citation belongs in an assistance response. For optional PDF testing, copy the fixture to scratch, copy `NotoSansSC-VF.ttf` and `NotoSansCJK-OFL.txt` from `example/branding` into its `branding` folder and copy the `publishing` configuration from `example/kbforge.yaml`. Install the PDF and diagram dependencies and omit `--html-only`.

## Knowledge readiness

Open **Validate articles → Knowledge readiness** or run `python -m kbforge COLLECTION --knowledge-report`. JSON on stdout counts distinct article folders and editions by status. Language, product and extraction counts refer to published editions. Unreadable or invalid statuses count as unknown. Keep this local report private.

`validation` reuses managed publication checks, including missing files, links and collection policy. `advisory` groups review prompts separately by severity. These include missing link fragments, absent descriptive headings, generic image descriptions, identical whitespace-normalized section prose and missing products when other published editions use products. Fewer than 40 letters or digits outside headings prompts a manual coverage check. This heuristic includes image descriptions and does not measure accuracy or completeness. Report generation exits successfully even with findings. Use the normal preflight to decide publication.

## Incremental ingest

1. Fetch the catalog and check `version`. Use `(id, language)` as your local record key.
2. Fetch the document for each new key or changed `sha256`. Compare the response bytes to the listed hash before decoding the JSON and indexing its `text`.
3. If a hash differs or a document has disappeared, refresh the catalog and retry. A managed release can switch between the catalog and document requests. An incomplete sync should keep the last complete index.
4. Stage a complete replacement keyed by edition. Recheck identity and reject duplicate keys. Read the catalog again before committing. If its bytes changed or any step failed, discard the staged index and retry from discovery. A missing feed is not an empty catalog.
5. Atomically switch snapshots and remove absent editions from retrieval, caches and derived indexes. New languages add keys. Retirement removes them. A rollback can restore earlier keys and hashes. Compare hashes even if revisions decrease or stay equal. Treat a managed `release_id` as opaque. Standalone exports may omit it.

Publish static folders atomically. An internally consistent partial catalog cannot be distinguished from intentional withdrawals by hashing alone. Require a trusted site root and authenticated transport or controlled offline distribution. Isolate caches by access scope. On revoked access stop serving cached evidence immediately, even if synchronization failed. Apply retention policy to old snapshots and derived data.

Use `groups` and `language` for collection-specific filters, category navigation or coverage checks.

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
