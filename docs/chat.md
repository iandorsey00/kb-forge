# KB Forge Chat pilot

Chat is opt-in. The ordinary workspace, exported files, backups, offline reader and [published v1 API](api.md) require no model software. No publication or draft status changes during indexing. Use a test copy first.

| Entry point | Authority | Evidence |
| --- | --- | --- |
| Workspace → Chat | Local OS access to the loopback workspace, configured collection path and existing form token | Active published editions, plus drafts only with explicit opt-in |
| Reader → Chat | Existing reader access policy, including the configured proxy or anonymous policy | Current publication's API catalog, verified documents and allowlisted PDFs |
| Local service | Per-scope bearer secret, server to server only | Authorized snapshot supplied with that request |

Use a dedicated trusted workstation for review. Anyone with local workstation access can use the workspace. It has no per-user login. Do not forward it, put it behind the reader proxy or run it on a shared employee desktop. Anonymous LAN workspaces cannot enable review Chat. For employee access use only the published reader with the [authenticated proxy](network.md), applying the same policy to the entire origin including `/chat`, `/chat.js`, article and API paths. Permit same-origin POST to `/chat` and preserve Origin and Host. Anonymous reader mode makes **published** Chat anonymous too.

## Windows 11 local trial

Use PowerShell in the checkout. Install normal KB Forge prerequisites including Pandoc. Run these checks under the actual service account. Keep Ollama on 127.0.0.1, disable its cloud features with `OLLAMA_NO_CLOUD=1` in the Ollama server environment and restart it. Keep its browser origins restricted. Block outbound network access for inference and inbound access to ports 11434 and 8777. Never proxy either port. Use only already installed local models. No startup path pulls a model.

```powershell
ollama list
py -3.13 -m local_knowledge --check
py -3.13 -c "from kbforge.pdf_import import text_tools,ocr_tools,probe_pdf_tools; print(text_tools(),ocr_tools()); probe_pdf_tools(ocr_language='eng')"
```

Expect 1024 dimensions with the default embedding model. The generation check verifies local model metadata. Real generation is tested separately below. The PDF command exercises the isolated Poppler worker and English OCR. Use an empty language for Poppler alone or `chi_sim` for Simplified Chinese. Check PATH and Tesseract language packs in that account if it fails.

Run the following for a disposable local trial. The two long-lived child processes inherit their own environment at launch. Keep the same console open. Replace the fixture path with a reviewed test copy when ready.

```powershell
$env:KNOWLEDGE_REVIEW_KEY = py -3.13 -c "import secrets; print(secrets.token_hex(32))"
$env:KNOWLEDGE_PUBLISHED_KEY = py -3.13 -c "import secrets; print(secrets.token_hex(32))"
$service = Start-Process py -ArgumentList '-3.13 -m local_knowledge' -PassThru
$reviewKey = $env:KNOWLEDGE_REVIEW_KEY
Remove-Item Env:KNOWLEDGE_REVIEW_KEY
$site = Join-Path $env:TEMP ("lamp-" + [guid]::NewGuid())
py -3.13 -m kbforge .\tests\fixtures\lumen --export-site --include-api --html-only --output "$site"
$reader = Start-Process py -ArgumentList "-3.13 -m kbforge network serve --mode server --host 127.0.0.1 --port 8776 --site `"$site`" --allow-anonymous-read" -PassThru
Remove-Item Env:KNOWLEDGE_PUBLISHED_KEY
$env:KNOWLEDGE_REVIEW_KEY = $reviewKey
$env:KBFORGE_CHAT_COLLECTION = (Resolve-Path .\tests\fixtures\lumen).Path
$env:KBFORGE_CHAT_DRAFTS = '1'
py -3.13 -m kbforge "$env:KBFORGE_CHAT_COLLECTION" --port 8775
```

Open [review](http://127.0.0.1:8775/chat) and [published](http://127.0.0.1:8776/chat) in separate tabs. The example uses a loopback anonymous reader with fictional articles. Omit `--html-only` for publications that should include PDFs. Configure normal PDF publishing prerequisites first. Only original PDFs referenced by eligible editions enter the review feed. Reader Chat can only extract PDFs already exported alongside the API.

Stop the workspace with Ctrl+C and close the two child consoles to stop the service and reader. Close the parent console to discard temporary credentials. Keep long-lived secrets in protected service environments outside the repository, collection and exported site. Set only the needed keys. Removing them and restarting KB Forge disables Chat. Restart both components to clear memory caches or rotate keys. Stop Ollama separately if needed.

## Operator settings

| Process | Environment | Default |
| --- | --- | --- |
| Service and respective gateway | `KNOWLEDGE_REVIEW_KEY`, `KNOWLEDGE_PUBLISHED_KEY` | Unset. Distinct random ASCII secrets, minimum 32 characters |
| Service and gateway | `KNOWLEDGE_PORT` | 8777 on IPv4 loopback |
| Service | `OLLAMA_LOCAL_PORT` | 11434 on IPv4 loopback |
| Service | `KNOWLEDGE_MODEL`, `KNOWLEDGE_EMBED` | `qwen3.5:9b`, `qwen3-embedding:0.6b` |
| Service | `KNOWLEDGE_CONTEXT`, `KNOWLEDGE_TIMEOUT` | 8192 generation context, 120 seconds per model request |
| Service | `KNOWLEDGE_PROVIDER` | `ollama`. An administrator can instead install a trusted local Python module exporting `Provider()` with `embed(list[str])` returning one vector per string and `generate(dict)` returning cited text. This executes code with service permissions. Review for offline operation first. |
| Workspace | `KBFORGE_CHAT_COLLECTION`, `KBFORGE_CHAT_DRAFTS` | No collection, drafts excluded. Set an absolute path and use `1` to include drafts |
| Gateway | `KBFORGE_CHAT_TIMEOUT`, `KBFORGE_CHAT_OCR` | 300 seconds for service response, OCR off. Set `eng` or `chi_sim` for scanned pages |

## Retrieval and verification

Select an exact edition language. **Find passages** skips generation. **Ask** uses the last four questions in this tab to interpret follow-ups and retrieves fresh evidence each time. Prior generated answers are excluded from the prompt. Changing language, leaving the page or choosing **New chat** clears the thread. Close any open source tabs separately. Answers are plain text. Expand each numbered source to inspect the excerpt, status, heading or PDF page, edition link and revision. Verify every claim before use. The service validates reference numbers, which cannot establish factual correctness. Treat drafts as unapproved and OCR as approximate. Links point to the current edition and can change after edits or publication.

KB Forge uses the structured section extractor and image descriptions. It skips embedding the image bytes. The migration worker recovers text by page and optionally runs OCR on low-text PDF pages. Its existing limits apply, including 100 pages, 20 OCR pages and a 60-second conversion budget per file. Look for coverage warnings and compare scans manually. Image-only Markdown screenshots still need descriptions. An unavailable PDF leaves article text searchable.

The service splits sections into overlapping passages of up to 960 characters, combines inverse-frequency keyword scores and cosine similarity, and returns up to five passages. Extraction and vector caches are process-local. A cold question can take minutes. The gateway rechecks the eligible snapshot before returning results. Retired, withdrawn, missing or excluded editions never participate in new searches. Old cache entries can persist in RAM until eviction or restart. No persisted chat, disk index or browser storage is created. Disable request-body logging in surrounding infrastructure.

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

## Acceptance

```powershell
py -3.13 -m unittest discover -s tests -p test_chat.py
$env:KB_REAL_MODELS = '1'
py -3.13 -m unittest discover -s tests -p test_chat.py -v
Remove-Item Env:KB_REAL_MODELS
```

The optional test requires both default models. Confirm the real test runs and cites the 12 V specification. Manually ask about flicker, follow up about power, switch to Chinese, and check the linked evidence. Search for the proposed kit in each scope. Only review with drafts enabled should show LAMP-0003. Neither scope should show LAMP-0004. Retire a test draft and verify it disappears on the next query. Test an original text PDF and a scan. Confirm page numbers, OCR labels and source status. Stop Ollama and then the service and verify ordinary reading and editing continue.
