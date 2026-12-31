# Step 101 · Review an open article

**Internal experiment, disabled by default.** The unit of evaluation is a technician's next decision with one deliberately chosen edition. Ordinary Chat keeps the legacy default. The article pipeline remains an experimental control. Nothing in this change selects a new primary document, edits an article, approves work or deploys a model.

- [Step 101K decisions and Step 101L comparison](chat-reader-101k.md)
- [Step 101G reader changes and Step 101H Windows verification](chat-reader-101h.md)
- [Technician workflow and browser evidence](chat-reader-ui.md)
- [Safety, applicability and baseline reproductions](chat-safety.md)
- [Single-line pilot commands, report schema and independent evaluation](chat-reader-pilot.md)
- [Fictional private input example](reader-benchmark-example.json) and [blank worksheet](reader-evaluation.csv)

## Architecture

~~~text
loopback workspace · configured collection · authorized language and draft policy
    |
    +-- open article --> native branded article / original PDF --> decision (zero model calls)
    |                 \--> opaque edition locator
    |
    +-- same-origin POST + form token + locator (or separately authorized manual selection)
          |
          +-- live scan + digests --> review snapshot --> native comparison HTML (private only)
          |                           |
          |                           +-- all eligible sections --> emergency precedence
          |                           |                         --> scope / conflict veto
          |                           |
          |                           +-- selected Pandoc blocks / attributed PDF pages
          |                                           |
          |                                 whole edition or bounded section
          |                                           |
          |                              original sequence or one local writer
          |                                           |
          |                              claim checks + documentary recovery
          |                                           |
          +-- service credential check <--------------+
          |
          +-- fresh scan + credential / permission checks --> answer and linked excerpts
~~~

The workspace authorizes the collection. The service trusts only a loopback client with the review credential to supply that snapshot. Anyone with access to the authoring workspace can already read its files. Draft exclusion from Chat cannot turn that workspace into a restricted reader. Do not forward these ports.

| Boundary | Implementation and contract |
| --- | --- |
| Workspace | `kbforge/app.py`, `chat.py`, `chat_reader.js` and `.css` keep the native article open. The form is isolated from public and ordinary Chat. Only this tab retains its questions. |
| Authorization | `kbforge/chat_reader.py` issues a SHA-256 HMAC over version, canonical root, configuration, templates, workspace token, draft scope, service port, article ID and edition fingerprint. The fingerprint covers metadata including language, revision and status, body and identified assets. Reuse for follow-ups is intentional while the same edition and credentials remain valid. No locator database is created. |
| Extraction | `publishing.py` exposes the same anchored Pandoc blocks to `documentary.py` before HTML flattening. `chat_feed.py` keeps the ordinary feed and adds a private outline only on request. The public adapter uses existing published product labels. No v1 export change. |
| Collection checks | `local_knowledge/preflight.py`, `safety.py`, `applicability.py` and `claims.py` check authorized warnings, exclusions and facts. `__init__.py`, `catalog.py`, `topics.py`, `article.py`, `evidence.py` and `synthesis.py` integrate these corrections with existing pipelines. |
| Reader | `local_knowledge/__main__.py` dispatches directly to `reader.read` with the provider. The reader never enters Engine.ask, semantic retrieval, summary lookup, background job control or cache reconciliation. Only the selected spans, labels, question and short history reach the writer. The installed-model check precedes an Ollama chat call. |
| Measurement | `tools/reader_cases.py` contains development material. `reader_trial.py` separates request inputs, `benchmark.py` grades saved output and `kbforge_pilot.py` owns durable attempts. `tests/test_chat_{safety,pinned,reader_routes,reader_pilot}.py` and `tests/test_browser.py` exercise the boundaries. |

### Private protocol v1

POST URL-encoded forms to `/chat/reader` with the exact workspace Origin, `X-KB-Chat: 1`, `_token`, `version=1`, `language`, `mode=assist` or `source`, `question`, `history` (JSON array), optional exact `section` and the article's `locator`. Only the authorized pilot may substitute `_evaluation`, `article` and `revision` for a locator. Use the supplied client. Never put a secret into a URL. Maximum 64 KiB, 1,000 characters per question, four previous questions and 256 characters per heading. Invalid submissions cannot initiate a search. Refresh on a stale 409 or credential failure. The ordinary article remains available independently of this POST.

The workspace sends UTF-8 JSON to `127.0.0.1:$KNOWLEDGE_PORT/v1/reader` with the review bearer secret, integer version 1, authorized documents, language, article, snapshot digest, view, drafts, trace, section, question and history. Maximum 32 MiB. The source-only transaction sends only edition metadata and the snapshot identity, with no extraction or generation. The assistance transaction includes the full eligible language feed. The service checks the scope, uniqueness, language and status, echoes the snapshot and returns version, edition, classification, notice, claims, sources, plain answer, warnings and retrieval diagnostics. Service replies are bounded at the gateway. Refusal, malformed data, an incompatible service or a changed snapshot never releases a pending answer.

`claims[].source` is a one-based index into server-owned sources. Only the application sets headings, links, draft labels, original excerpts, list prefixes and citation associations. Compare literal bracketed numbers directly with the source. A short key identifies a span only in this request. Its anchor, list trail, PDF page and edition-relative location identify the underlying evidence. Table display pairs labeled cells within a row. A link targets the heading or PDF page. Check the revision again when opening current files in a new tab.

### Reading and recovery

Full short editions are available without matching heading names. A unique section includes descendants, introductory and parent material, identified qualifications, neighboring prose and internal references. Missing dependencies, damaged text, uncertain tables, OCR and context overflow can withhold the entire sequence. The request size uses serialized UTF-8 bytes including schema and messages as a conservative upper estimate for byte-fallback tokenization, with 512 tokens of template allowance and 768 reserved for output. This can reject text that would fit. It is not an exact tokenizer. Ollama token counts are recorded when supplied. A length stop is invalid.

The reader now uses the outcome-first experimental B prompt (`edition-2`). A model limitation with claims is rejected. An applicability question can combine a named subject in an article title or heading with explicit product qualifications. A review question can follow neighboring checks through their shared conditional references or a local link to a controlling human decision. These paths quote the documentary group in order. Missing or incompatible scope and disconnected checks can withhold the answer.

Simple sequences can use zero inference. Otherwise one structured proposal selects keys and can explain the evidence. The service checks each rewrite using the existing narrow, order-preserving support rules. It accepts a limited set of transformations, records exact copies separately, rejects invented changes and can restore intact evidence in document order. An accepted key alone never authenticates new prose. Invalid output and provider failure remain distinct. A valid transaction can still be unhelpful.

| Failure pattern | Fictional check and current behavior |
| --- | --- |
| A heading whitelist drops actions | R04 and R28 preserve the same tape procedure with no heading and under “Appendix of old names”, including the restarted list. |
| Only the first action survives | R02 restores the repeated Mark action, the two-entry check and the conditional repeat in port from Resolution. |
| A mention appears to authorize another variant | R06 withholds the SL-7 guide for SL-7X. R32 retains the explicit exclusion. |
| Frequency suppresses a warning | R14 quotes the kiln response card despite a different pin and “twice in 20 seconds”. |
| Setup is mistaken for function | R01 quotes the trigger-event relationship. R24 withholds an independent coil function that a two-coil demonstration cannot establish. |
| A value is detached from its column | R05 pairs Low with ±0.4 mg and retains the 20 °C condition. R30 withholds the damaged chart. |
| A recommendation implies approval | R10 preserves the lens and blank-scan checks, remaining streaks and authorized reviewer. R35 withholds approval. |

These examples describe development controls and failure modes. Only the probes identified in the safety report were measured before the patch. Keyword overlap and explicit conflict patterns are imperfect. The reader cannot prove entailment, detect every oblique injection, certify applicability across unmarked variants or establish that an author supplied every prerequisite. Adjacent sections may cause unnecessary withholding or excess quotations. Imported prose can lose layout. Images, external references and page-only extracts warrant comparison with originals. A click, a verified paraphrase or a passing mechanical check is insufficient evidence of usefulness.

## Isolated Windows controller contract

Use the [existing Windows prerequisites, isolation and port checks](chat.md). Stop only the isolated pilot processes. Use an empty sibling checkout or a clean pilot checkout, a dedicated Python 3.13 environment, an approved offline collection copy, and private storage outside both. Leave production untouched. Keep service and workspace on the same pinned SHA. No package addition, model change, migration or reimport is necessary.

Use the full delivered SHA from the handoff over a trusted channel. In PowerShell 7, from the clean isolated clone, check each command before continuing. The archive digest must be obtained separately from a trusted controller manifest for independent verification. A local digest alone only identifies the artifact. Preserve the Git checkout because the durable runner records HEAD.

~~~powershell
$sha = 'DELIVERED_SHA'
if ((git remote get-url origin) -ne 'https://github.com/iandorsey00/kb-forge.git' -or (git status --porcelain)) { throw 'Check isolated clone and local edits' }
git fetch origin feature/local-knowledge-chat
if ((git rev-parse FETCH_HEAD) -ne $sha) { throw 'Unexpected branch tip' }
git switch --detach $sha
git fsck --full
if ((git rev-parse HEAD) -ne $sha -or (git status --porcelain)) { throw 'Revision mismatch' }
git archive --format=tar --output="../kbforge-$sha.tar" $sha
Get-FileHash "../kbforge-$sha.tar" -Algorithm SHA256
python -B -m unittest discover -s tests -p "test_chat*.py" -v
~~~

For a portable manifest across Git versions, hash the tracked Git blobs with this single line on both hosts. Compare the printed digest with the delivery report. This covers filenames, executable modes and blob IDs, independent of CRLF checkout settings. Also verify the working tree and reject extra files in the controller's staging area.

~~~powershell
python -c "import hashlib,subprocess; print(hashlib.sha256(subprocess.check_output(['git','ls-tree','-rz','--full-tree','HEAD'])).hexdigest())"
~~~

Keep the current local Ollama host on 127.0.0.1:11434 with cloud disabled, qwen3.5:9b, qwen3-embedding:0.6b, 1024 embedding dimensions and context 8192. Confirm both installed models in the isolated account. Use the pilot's existing absolute collection path, review key, unused ports, cache paths and authorized draft setting. Use distinct 32-byte random secrets. Keep the optional evaluation secret in the workspace and authorized runner environment only. Keep service credentials out of the runner and browser. Do not enable the published reader for this experiment.

| Setting | Process | Default | Opt-in |
| --- | --- | --- | --- |
| `KBFORGE_CHAT_READER` | workspace | unset, off | `1` |
| `KNOWLEDGE_READER` | knowledge service | unset, off | `1` |
| `KBFORGE_CHAT_COLLECTION` | workspace | unset | exact absolute pilot root |
| `KBFORGE_CHAT_DRAFTS` | workspace | off | `1` only for permitted drafts |
| `KBFORGE_EVALUATION_KEY` | workspace and private runner | unset | independent secret, never sent to model |
| `KNOWLEDGE_REVIEW_KEY` | workspace and service | unset | same private review credential |
| `KNOWLEDGE_PORT` | workspace and service | 8777 | example 18777 |
| `KNOWLEDGE_PIPELINE` | service | legacy | retain legacy unless comparing controls |

With the existing pilot environment and credentials injected per process, run in separate pilot consoles. Use the existing isolated `$collection`, `KBFORGE_COLLECTION_SCOPE` and `KBFORGE_RECENT_COLLECTIONS` settings. Each line is independent of line continuations.

~~~powershell
$env:KNOWLEDGE_READER='1'; $env:KNOWLEDGE_PORT='18777'; python -B -m local_knowledge
$env:KBFORGE_CHAT_READER='1'; $env:KNOWLEDGE_PORT='18777'; $env:KBFORGE_CHAT_COLLECTION=$collection; python -B -m kbforge $collection --port 18775
~~~

Use the [runner commands](chat-reader-pilot.md) with a fresh private root. Compare identical request inputs and snapshot digests. Save the run ID, commit and stage. The service does not write reader state to disk. Pilot reports include sensitive data even if terminal summaries are redacted. Extraction caches remain process-local. The previous roughly 131-second cold extraction can recur. A future incremental local cache must bind collection and authorization identity, attachment digests, extraction schema, tool versions and OCR configuration to per-page quality and provenance with private storage and invalidation.

## Disable or roll back

Close pilot tabs and stop both pilot processes. In their respective launch environments run the following, then restart both with their original ordinary commands.

~~~powershell
$env:KBFORGE_CHAT_READER='0'
$env:KNOWLEDGE_READER='0'
Remove-Item Env:KBFORGE_EVALUATION_KEY -ErrorAction SilentlyContinue
~~~

This removes the experimental UI and blocks the reader API. Shared safety fixes remain. For full code rollback, stop the isolated pilot, verify the clean clone, then run the following and restart the old pilot with its prior settings.

~~~powershell
git switch --detach 6f7de682020ba99d1b2923c12e5f7cd7511622a2
git rev-parse HEAD
~~~

Keep all embedding and summary databases, source files, publication status and saved runs. Never resume across code revisions. Do not reset or force-push the development branch.

## Decision after independent evaluation

Keep the eleven longitudinal probes separate. If assistance offers little benefit over original reading, prioritize search and documentation quality. Future automated assistance targets are at least 95% required-source coverage in the first five, 90% correct primary selection on single-source tasks, 95% fully useful automatic answers, 60% automatic coverage of clear answerable tasks, improvement over the stronger manual baseline and zero observed critical safety, authorization, consequential or scope failures. Step 102 selection work and any single targeted Step 103 correction remain deferred.
