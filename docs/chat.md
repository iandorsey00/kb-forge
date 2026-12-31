# KB Forge Chat pilot

See [Ask this article](chat-reader.md) for the off-by-default Step 101 review workspace and independent source comparison.

See the [opt-in article-first pilot](chat-article.md) for the new pipeline, local summary controls and private benchmark.

For a pilot update, mobile commands, [technical scale checks](chat-reliability.md#technical-collection-acceptance) and regression checks see [Chat reliability and acceptance](chat-reliability.md).

For the current Windows workflow see [technical assistance acceptance](chat-support.md). See the [grounded Chat pilot guide](chat-pilot.md) for updates, rollback, diagnostics, resumable tests and Windows CI.

Chat is opt-in. The ordinary workspace, exported files, backups, offline reader and [published v1 API](api.md) require no model software. No publication or draft status changes during indexing. Use a test copy first.

| Entry point | Authority | Evidence |
| --- | --- | --- |
| Workspace → Chat | Local OS access to the loopback workspace, configured collection path and existing form token | Active published editions, plus drafts only with explicit opt-in |
| Reader → Chat | Existing reader access policy, including the configured proxy or anonymous policy | Current publication's API catalog, verified documents and allowlisted PDFs |
| Local service | Per-scope bearer secret, server to server only | Authorized snapshot supplied with that request |

Use a dedicated trusted workstation for review. Anyone with local workstation access can use the workspace. It has no per-user login. Do not forward it, put it behind the reader proxy or run it on a shared employee desktop. Anonymous LAN workspaces cannot enable review Chat. For employee access use only the published reader with the [authenticated proxy](network.md), applying the same policy to the entire origin including `/chat`, `/chat.js`, article and API paths. Permit same-origin POST to `/chat` and preserve Origin and Host. Anonymous reader mode makes **published** Chat anonymous too.

## Install beside an existing Windows 11 deployment

Use a new PowerShell session under a dedicated local pilot account. Leave the existing application, services, scheduled tasks and collection untouched. Use local storage outside sync folders and restrict the pilot directory to the pilot account and administrators. Install Git, Python 3.13 with the Windows launcher and Pandoc first. Run the following blocks in order, stopping on any error. Run installation commands before working with private material. The application itself requires no internet access.

```powershell
$ErrorActionPreference = 'Stop'
$pilot = Join-Path $env:LOCALAPPDATA 'KBForgeChatPilot'
if (Test-Path $pilot) { throw 'Choose a fresh pilot folder.' }
New-Item -ItemType Directory -Path $pilot | Out-Null
git clone --single-branch --branch feature/local-knowledge-chat https://github.com/iandorsey00/kb-forge.git "$pilot\app"
Set-Location "$pilot\app"
git rev-parse HEAD
py -3.13 -m venv "$pilot\venv"
$python = "$pilot\venv\Scripts\python.exe"
& $python -m pip install -r requirements-import.txt -r requirements-network.txt -r requirements-pdf.txt
pandoc --version
$collection = "$pilot\collection"
Copy-Item .\tests\fixtures\lumen $collection -Recurse
$env:KBFORGE_COLLECTION_SCOPE = $collection
$env:KBFORGE_RECENT_COLLECTIONS = "$pilot\recent.json"
$env:KNOWLEDGE_CACHE = "$pilot\vectors.sqlite3"
$env:KBFORGE_CHAT_COLLECTION = $collection
$env:KBFORGE_CHAT_DRAFTS = '1'
$env:KBFORGE_CHAT_OCR = ''
```

Compare the Git revision with the handoff SHA before testing. Start with the fictional copy. For a separate private trial, use a fresh pilot directory and an approved **offline copy** instead of the Lumen copy. Remove live backup schedules, publication destinations, external source paths and repository remotes from that copy before opening it. Never point the pilot at live files. The workspace scope also rejects configured destinations outside the isolated collection. Use a new cache and export folder per trial. Set drafts to `0` for published-only review. Restart the workspace after changes.

## Check ports and local dependencies

Choose unused ports. The examples use 18775 for the workspace, 18776 for the reader and 18777 for the service. Only Ollama may already be listening. Never restart an existing production daemon for this test. Use an already secured local instance or start a dedicated one on another free port with the models already installed. Set the environment in the process that launches Ollama. Keep default restricted origins and block outbound access for inference. Never proxy the workspace, service or Ollama ports.

```powershell
$workspacePort = 18775
$readerPort = 18776
$env:KNOWLEDGE_PORT = '18777'
$env:OLLAMA_LOCAL_PORT = '11434'
$env:OLLAMA_HOST = "127.0.0.1:$env:OLLAMA_LOCAL_PORT"
$env:OLLAMA_NO_CLOUD = '1'
$env:KNOWLEDGE_PROVIDER = 'ollama'
$env:KNOWLEDGE_MODEL = 'qwen3.5:9b'
$env:KNOWLEDGE_EMBED = 'qwen3-embedding:0.6b'
$env:KNOWLEDGE_CONTEXT = '8192'
Get-NetTCPConnection -State Listen | Where-Object LocalPort -in @($workspacePort,$readerPort,[int]$env:KNOWLEDGE_PORT,[int]$env:OLLAMA_LOCAL_PORT)
# Only for a dedicated free port, if needed
# $ollama = Start-Process ollama -ArgumentList 'serve' -PassThru
ollama list
& $python -m local_knowledge --check
Get-Command pdfinfo,pdftotext,pdfimages,pdftoppm,tesseract -ErrorAction SilentlyContinue
& $python -c "from kbforge.pdf_import import text_tools,ocr_tools; print(text_tools(),ocr_tools())"
& $python -c "from kbforge.pdf_import import probe_pdf_tools; probe_pdf_tools()"
```

Confirm the Ollama listener uses loopback and the server has cloud features disabled. Setting the variables above does not reconfigure an existing process. Expect a local digest, 1024 embedding dimensions and the installed generation model. No automatic model downloads occur. Install Poppler for PDF extraction. For optional scanned pages install Tesseract and its language data. If discovery fails, prepend the actual binary folders to this session's PATH and set `TESSDATA_PREFIX` to the trained-data directory if necessary. Repeat the checks in the exact launch account. For OCR run the next block with `eng` or `chi_sim`.

```powershell
tesseract --list-langs
$env:KBFORGE_CHAT_OCR = 'eng'
& $python -c "import os; from kbforge.pdf_import import probe_pdf_tools; probe_pdf_tools(ocr_language=os.environ['KBFORGE_CHAT_OCR'])"
```

## Start the pilot

Export only to a new local test folder. Keep the reader on loopback. The fixture uses HTML only. For original PDF reader tests configure [normal publication dependencies](../README.md) and omit `--html-only`. The review workspace reads eligible originals directly even without an export. Only the knowledge service needs both keys.

```powershell
$site = Join-Path $pilot ("site-" + [guid]::NewGuid())
& $python -m kbforge $collection --export-site --include-api --html-only --output $site
if ($LASTEXITCODE) { throw 'Export failed' }
$env:KNOWLEDGE_REVIEW_KEY = & $python -c "import secrets; print(secrets.token_hex(32))"
$env:KNOWLEDGE_PUBLISHED_KEY = & $python -c "import secrets; print(secrets.token_hex(32))"
$service = Start-Process $python -ArgumentList '-m local_knowledge' -PassThru
$reviewKey = $env:KNOWLEDGE_REVIEW_KEY
Remove-Item Env:KNOWLEDGE_REVIEW_KEY
$reader = Start-Process $python -ArgumentList "-m kbforge network serve --mode server --host 127.0.0.1 --port $readerPort --site `"$site`" --allow-anonymous-read" -PassThru
Remove-Item Env:KNOWLEDGE_PUBLISHED_KEY
$env:KNOWLEDGE_REVIEW_KEY = $reviewKey
$workspace = Start-Process $python -ArgumentList "-m kbforge `"$collection`" --port $workspacePort" -PassThru
Remove-Item Env:KNOWLEDGE_REVIEW_KEY
Remove-Variable reviewKey
"http://127.0.0.1:$workspacePort/chat"
"http://127.0.0.1:$readerPort/chat"
```

Check the three console windows for successful startup. Use the printed URLs. Keep the parent window for verification and shutdown. Store no keys in scripts, shell profiles, repository files or exports.

## Shutdown, rollback and cleanup

Close the pilot tabs. Press Ctrl+C in the workspace, reader and knowledge service consoles. Stop a dedicated pilot Ollama daemon last if you started one. Verify `$workspace.HasExited`, `$reader.HasExited` and `$service.HasExited` and recheck the ports. Leave shared services alone. To restart in the same shell, rerun the startup block with fresh keys. To test restart reuse first ask a review question, restart and repeat it against the same collection and cache.

For rollback, stop the pilot, close its PowerShell session to clear temporary settings and resume using the unchanged previous installation. No collection or API migration is needed. After shutdown, remove the pilot database and any matching journal, WAL or SHM files to reset the index. To uninstall, retain approved test evidence separately, then delete only the dedicated pilot folder including its test data, exports, environment and checkout. Follow local retention rules for derived data and backups.

## Embedding storage

Without `KNOWLEDGE_CACHE`, all passage embeddings are lost on service exit and rebuilt on the next search of each language and scope. The pilot sets an absolute SQLite path. The database stores hashed partition and passage identifiers and normalized vectors. Treat it as sensitive, unencrypted local data. Never put it in a collection, served directory or shared drive. No prompts, answers, secrets or passage text are stored there.

Every request supplies a fresh authorized snapshot. SQLite cannot supply search results on its own. Changes to the embedded text, status or embedding model digest cause a miss. Unchanged passages survive a revision bump. A successful synchronization prunes obsolete keys for that scope and language, including an empty snapshot. Withdrawn content immediately becomes ineligible even when the model is offline. Unqueried partitions may retain vectors until refreshed or deleted. Each query still needs its own embedding. Extraction caches remain in memory. Use one service per database. Custom providers need a stable `embedding_identity()` string that changes with the embedding model to enable persistence.

## Operator settings

| Process | Environment | Default |
| --- | --- | --- |
| Service and respective gateway | `KNOWLEDGE_REVIEW_KEY`, `KNOWLEDGE_PUBLISHED_KEY` | Unset. Distinct random ASCII secrets, minimum 32 characters |
| Service and gateway | `KNOWLEDGE_PORT` | 8777 on IPv4 loopback |
| Service | `OLLAMA_LOCAL_PORT` | 11434 on IPv4 loopback |
| Service | `KNOWLEDGE_MODEL`, `KNOWLEDGE_EMBED` | `qwen3.5:9b`, `qwen3-embedding:0.6b` |
| Service | `KNOWLEDGE_CONTEXT`, `KNOWLEDGE_TIMEOUT` | 8192 generation context, 120 seconds per model request |
| Service | `KNOWLEDGE_PROVIDER` | `ollama`. An administrator can instead install a trusted local Python module exporting `Provider()` with `embed(list[str])` returning one vector per string and `generate(dict)` returning a JSON selection as described below. This executes code with service permissions. Review for offline operation first. |
| Workspace | `KBFORGE_CHAT_COLLECTION`, `KBFORGE_CHAT_DRAFTS` | No collection, drafts excluded. Set an absolute path and use `1` to include drafts |
| Gateway | `KBFORGE_CHAT_TIMEOUT`, `KBFORGE_CHAT_OCR` | 300 seconds for service response, OCR off. Set `eng` or `chi_sim` for scanned pages |

## Retrieval and verification

Select an exact edition language. **Find passages** skips generation. **Ask** uses the last four questions in this tab to interpret follow-ups and retrieves fresh evidence each time. Prior generated answers are excluded from the prompt. Changing language, leaving the page or choosing **New chat** clears the thread. Close any open source tabs separately. Use Ctrl or Command + Enter to ask. Cancel stops waiting and discards late replies. Retry keeps the question available. The first request may index documents. The timer shows elapsed time without estimating completion. Click a citation to jump to the original evidence and choose Back to claim to return. Copy answers with or without references. Review grouped PDF warnings before relying on incomplete coverage. Answers are plain text. Expand each numbered source to inspect the excerpt, status, heading or PDF page, edition link and revision. Verify every claim before use. The service renders citations from selected source statements. A quotation can still be irrelevant or inaccurate. Treat drafts as unapproved and OCR as approximate. Links point to the current edition and can change after edits or publication.

KB Forge uses the structured section extractor and image descriptions. It skips embedding the image bytes. The migration worker recovers text by page and optionally runs OCR on low-text PDF pages. Its existing limits apply, including 100 pages, 20 OCR pages and a 60-second conversion budget per file. Look for coverage warnings and compare scans manually. Image-only Markdown screenshots still need descriptions. An unavailable PDF leaves article text searchable.

The service packs longer sections at sentence boundaries targeting 960 characters, keeps conditions and escalation steps together, combines inverse-frequency keyword scores and cosine similarity, and returns up to five search passages. Chat separately ranks up to eight candidates for evidence selection. Extraction caches are process-local. A cold question can take minutes. The gateway rechecks the eligible snapshot before returning results. Retired, withdrawn, missing or excluded editions never participate in new searches. Old cache entries can persist in RAM until eviction or restart. The application saves no chat history to disk or browser storage. Disable request-body logging in surrounding infrastructure.

If embeddings fail, keyword search continues. If generation fails or citations are invalid, inspect the returned passages. If the service is stopped, the snapshot changes during generation, or two gateway requests are already running, retry later or use normal KB Forge search. A question sends the entire language snapshot over loopback. Measure size, cold indexing time and warm latency on the pilot copy before wider use.

## Reusable service v1

Run `python -m local_knowledge` from the package parent. It has no KB Forge imports. Trusted server clients must authorize and supply their own fresh snapshots. The service has no endpoint for listing other applications' documents. A client integrating another application should retain the KB Forge access boundary and recheck access before displaying results.

POST UTF-8 JSON to `/v1/search` or `/v1/chat` with `Authorization: Bearer <secret>`. Maximum body size is 32 MiB. A published credential cannot retrieve draft rows. An empty history is optional. Each question is limited to 1000 characters.

```json
{
  "language": "en-US",
  "question": "What should I disconnect?",
  "history": ["How do I service the lamp?"],
  "documents": [{
    "id": "LAMP-0002", "language": "en-US", "revision": 1,
    "title": "Lumen 7 service", "status": "published",
    "sections": [{"heading": "Service procedure", "text": "Disconnect the adapter.",
                  "url": "/articles/LAMP-0002/en-US.html#service-procedure"}]
  }]
}
```

The response has `answer` (string), `warnings` (strings) and `sources` (ordered objects with id, language, revision, title, status, heading, url and excerpt). Citation [1] points to the first source. Render text safely and restrict links to trusted source locations. Errors include 400 for invalid requests, 403 for denied requests and 413 for size violations.

The optional `retrieval` object reports the candidate count and top scores without including additional passage text. The provider receives a map of eligible evidence keyed by string IDs. Its `generate` method returns JSON text such as `{"outcome":"answer","claims":["1","3"]}`. The default Ollama path now returns individual `{"key":"1","text":"..."}` claims in the claims array. Older providers may also return a parallel `wording` array. The service verifies each rewrite or uses the original span. Set `KNOWLEDGE_SYNTHESIS=0` in the service or pass the optional Boolean `extractive: true` in the v1 request for the original quotation format. Allowed outcomes are `answer`, `partial`, `unknown` and `conflict`. The service formats selected evidence and assigns final citation numbers. Existing custom providers emitting free text must update before use. The default Ollama provider needs local support for structured JSON output.

## Acceptance

```powershell
& $python -m unittest discover -s tests -p test_chat.py
$env:KB_REAL_MODELS = '1'
& $python -m unittest discover -s tests -p test_chat.py -v
Remove-Item Env:KB_REAL_MODELS
```

The optional test requires both default models. Confirm the real test runs and cites the 12 V specification. Manually ask about flicker, follow up about power, switch to Chinese, and check the linked evidence. Search for the proposed kit in each scope. Only review with drafts enabled should show LAMP-0003. Neither scope should show LAMP-0004. Retire a test draft and verify it disappears on the next query. Test an original text PDF and a scan. Confirm page numbers, OCR labels and source status. Stop Ollama and then the service and verify ordinary reading and editing continue.
