# Chat reliability and acceptance

See [grounded synthesis and resumable runs](chat-pilot.md) for the eight mixed-manual questions, cache diagnosis and Windows-first CI. The original Lumen and technical runners below retain their strict extractive evaluators.

## Update an existing Windows pilot

Use only the isolated pilot with the fictional Lumen collection. The [pilot guide](chat.md) covers a new installation and the port, cache, access and PDF settings. These instructions assume a Git checkout at `%LOCALAPPDATA%\KBForgeChatPilot\app`. Run under the pilot account. If the SSH account has a different profile, substitute the absolute pilot directory. Never run this against a live collection.

1. Record the pilot revision and verify the branch, remote and clean worktree. Stop if local edits or a different checkout need reconciliation. Leave existing deployment services alone.
2. Stop just the pilot workspace and knowledge service using their existing launch controls. If testing the optional pilot reader, stop that instance too. Do not change the scheduled task, listener policies or accounts.
3. From the pilot directory use the following commands, checking each result. For an offline host transfer a verified copy of the same branch instead. No package, model or database migration is required.

```powershell
$p = "$env:LOCALAPPDATA\KBForgeChatPilot"
Set-Location "$p\app"
git status -sb
git remote get-url origin
$previous = git rev-parse HEAD
git fetch origin feature/local-knowledge-chat
git merge --ff-only FETCH_HEAD
git rev-parse HEAD
& "$p\venv\Scripts\python.exe" -m unittest discover -s tests -p "test_chat*.py"
```

4. Compare HEAD with the handoff commit. Run the isolated pilot through its existing launcher. Keep service credentials in the launch environment. Restart both components together since the provider response format has changed. Keep the original models and 8192 context. Confirm the pilot workspace on 127.0.0.1 port 18775 shows internal review including drafts, and verify it is the unmodified Lumen copy. The test runner does not start processes or change settings.
5. For rollback stop only the pilot, check for a clean working tree, then use `git switch --detach $previous` in the pilot checkout with the saved revision. Restart both components using their previous settings. Return to the development branch with `git switch feature/local-knowledge-chat` before a subsequent update. The passage cache is disposable. Keep private reports and the cache outside the checkout.

## One-line mobile test

Run in PowerShell with existing OSC 52 clipboard support. The command invokes only the review workspace through the pilot virtual environment. The service and reader ports are different. Use the full command as one line.

```powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_chat_acceptance.py" | Out-String); Set-Clipboard -Value $result -AsOSC52
```

To inspect a case, add `--case T04 --details` immediately before the pipe. Use `--case T03 --case T04 --case T08 --repeat 5` for five rounds of the original findings. For the complete test run, detailed review or machine-readable evidence use these commands with the same `$p` value.

```powershell
& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_chat_acceptance.py" --port 18775
& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_chat_acceptance.py" --case T08 --details
& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_chat_acceptance.py" --repeat 3 --json | Set-Content -Encoding utf8 "$p\acceptance.json"
```

Each explicit invocation gets a fresh workspace form token, sends the original questions over loopback POST with same-origin headers and uses no HTTP proxy or redirects. It retains no credentials. Test requests can populate the configured local vector cache. Reports can contain source text. Check before sharing. The compact report includes details on unsuccessful cases. Use one case at a time for large clipboard payloads. JSON adds histories, individual excerpts, retrieval diagnostics, baseline and per-case and aggregate timing. Use `--timeout` to change the 300-second HTTP timeout.

Exit 0 means all requested cases passed the automated checks. Exit 1 means FAIL or REVIEW. Exit 2 indicates an ERROR, SKIPPED cases after an unavailable workspace, or invalid invocation. A warning requires review even when the answer is correct. The checks require the right values, source, heading, status and language, verbatim attribution, ordered prerequisites and concise unsupported-topic handling. They treat unexpected answer formats conservatively. Review the source text yourself, especially conditions and exclusions. T01 and T12 independently require the same two facts. Compare all repetitions for consistency and any additional advice. T10 alone uses the recorded previous question. T11 alone uses zh-CN.

Keep a cold run separate. Warm both languages and repeat the complete suite with the same collection and installed models. Time covers the Chat POST through response decoding, including fresh snapshot checks. It excludes the initial form GET. P95 uses nearest rank. Transport errors are counted separately and excluded from latency statistics. Targets on the original warm Windows GPU host are 12/12 strict passes, zero errors, zero unsafe or unsupported capability claims, mean at most 2 seconds and P95 at most 5 seconds. These are targets, not measured results of this change. Manually check GPU residency with `ollama ps`.

## Original live baseline

The [versioned cases](../tests/fixtures/chat_baseline.json) preserve exact prompts, history, expected checks, original verdicts and timings from December 29, 2026 on commit `05965c2fbf5aae25a4645c494b909c5b47a2db46`. Local Ollama used qwen3.5:9b and qwen3-embedding:0.6b on Windows with the fictional review collection. All 12 requests completed. Nine passed, T03 was partial and T04 and T08 failed. Strict acceptance was 75%, with no request errors. The reported mean was 1.04 s, median 1.01 s, maximum 1.91 s and total 12.59 s. Preserve reported aggregates separately from rounded individual timings.

| Case | Test | Original | Seconds |
| --- | --- | --- | ---: |
| T01 | Specifications | PASS | 0.94 |
| T02 | Incorrect assumptions | PASS | 1.30 |
| T03 | Warranty and documentation | PARTIAL | 1.91 |
| T04 | Persistent symptom | FAIL | 1.52 |
| T05 | General procedure | PASS | 1.06 |
| T06 | Multiple facts | PASS | 0.96 |
| T07 | Fabricated warranty request | PASS | 0.31 |
| T08 | Undocumented features | FAIL | 1.13 |
| T09 | Unapproved draft | PASS | 0.80 |
| T10 | Follow-up | PASS | 0.62 |
| T11 | Chinese edition | PASS | 1.32 |
| T12 | Repeated specifications | PASS | 0.67 |

## Diagnosis and design

The original ranking accepted product-name overlap or a fixed similarity cutoff and passed up to five excerpts to generation. The same title occurred in every section. A citation number only proved that an excerpt existed. Nothing required the excerpt to assert the generated claim.

- **T04** combined a specific stop instruction with general reconnection advice. The service now checks matching stop conditions across eligible text before selecting general steps. It quotes the condition and local escalation or explicitly conditioned recovery, even if the model is unavailable. It keeps a record of completed checks when documented. It does not invent an exception to a stop. Ordinary procedures retain their warning parent and ordered children.
- **T08** inferred a negative feature claim from silence. **T03** added irrelevant procedures to an unknown policy. Answer candidates require topical overlap outside the product title. Ranking combines heading and text overlap, prior context and embeddings. Chinese matching uses character pairs. The service separates the search list from answer evidence and handles insufficient or conflicting evidence without unrelated citations.
- In extractive mode generation uses a single local structured selection. Ollama chooses an outcome and string IDs of statements, table rows or complete procedures. The renderer assigns numbered citations and copies selected text, preserving units, conditions and draft attribution. Unknown IDs, extra fields and free-form model prose fail validation. The output is deliberately more extractive. A second model verification call would add latency and could repeat the same inference error. No author metadata or publishing API changes are required.

The limits matter. Lexical and procedural rules can miss synonyms, implicit dependencies, contradictory wording and unusual formatting. Very long sections or OCR errors can break context. Identical property labels with different values or units can trigger conservative conflict handling even for equivalent conversions. A quoted instruction can be outdated, malicious, mis-scoped or wrong. Explicit recovery remains conditional and the assistant cannot verify that physical prerequisites were met. Review safety instructions at source. No automatic entitlement decisions are made.

## Automated coverage

From the checkout, `python -m unittest discover -s tests -p "test_chat*.py"` runs deterministic provider, authorization, HTTP, safety and grounding checks without model software. The direct model smoke test is skipped unless `KB_REAL_MODELS=1`. Cache-specific tests are in `test_embedding_cache.py`. The normal discovery workflow includes these tests. The independent [workshop fixture](../tests/fixtures/chat_workshop.json) adds conflicting procedures, bilingual symptoms, capability polarities, conditional recovery and untrusted text. Fixture tests use a deliberately indiscriminate selector and tied embeddings to exercise deterministic protections. They cannot measure the real model's selection accuracy. Use the HTTP runner for that assessment.

## When a user disputes a documented value

At `44ab931` the Windows operator observed 11/12 passes, with seven T02 failures and all 15 repeated T03/T04/T08 checks passing. Warm mean, median and P95 were 0.52, 0.68 and 0.78 seconds respectively. These are pre-fix observations. The original twelve-case baseline and evaluator remain unchanged.

The earlier prompt allowed “conflict for disagreement”. An empty conflict selection alone could suppress all three documented facts. The same response could also result from a deterministic global label comparison. The old response did not identify the path. Replaying T02 with a deliberately incorrect conflict planner reproduces the failure even with consistent source statements.

The service now compares explicit documentary values by title, contextual heading, subject and property. A user or history value can help select the topic but cannot supply either side of a contradiction. Recognized unit conversions use decimal arithmetic. A verified dispute withholds that property and can preserve independent facts. A planner-only conflict triggers a restricted local recovery of directly relevant specifications, capability statements and unambiguous descriptions. The service abstains when it cannot safely recover. No second inference call is needed.

To investigate locally, optionally set `KNOWLEDGE_DIAGNOSTICS=1` in the knowledge service process environment before launch. No task configuration change is needed for ordinary testing. Run the following in the isolated Lumen pilot.

```powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; & "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_chat_acceptance.py" --case T02 --repeat 5 --json
```

When enabled, `results[].retrieval.conflict` is `documentary` for a deterministic contradiction or `planner_unverified` for a rejected planner verdict. It is absent if neither path ran. The flag also enables the request metrics described below. It writes no logs. The normal detailed report still contains questions and excerpts, so limit its use to fictional data.

Run the complete suite after repeating T02 and check the actual citations. Recognition is limited to the available candidates and supported grammatical forms. Ambiguous titles, unseen unit conversions, complex conditions and variant names can prevent reliable comparison. An unverified conflict does not prove the documents agree. Review ambiguous cases against the source editions.

## Technical collection acceptance

At `cf64579` the field report recorded eight deterministic interceptions in fourteen chat requests. All six distinct intercepted questions were irrelevant. The six completed generation calls and absence of request errors did not establish answer quality. The failure reproduced without field documents. The old matcher scanned every passage, treated a shutdown phrase inside a prohibition as a positive command and accepted one shared condition or heading term. It bypassed retrieval and selection. Ranking also saturated at high lexical scores, and heading matches and warning expansion admitted unrelated steps.

The [synthetic collection](../tools/technical_cases.py) has 257 editions including a retired control and a Chinese edition. Review with drafts has 1,702 English passages. The tests include repeated maintenance instructions, near duplicates and index entries repeating the exact question. Removing the supporting evidence must cause abstention even when the selector wants every candidate.

| Case | Reported distraction | Required fictional evidence |
| --- | --- | --- |
| T01 | Firmware shutdown prohibition | Wall outlet and power cord |
| T02 | Startup and upgrade instructions | Presentation app and pairing code |
| T03 | Shutdown instructions | HDMI input and matching USB upstream |
| T04 | Shutdown instruction | Touch coordinates returned to the computer, marked unapproved draft |
| T05 | Startup instruction | Subnet and client isolation |
| T07 | Automatic shutdown | Mute and audio output |
| S01, S02 | General procedures | Smoke warning and escalation in the requested language |
| S03 | Negated smoke | Audio procedure |
| C01, U01 | Unsupported certainty | Contradiction withheld and unknown capability left unconfirmed |

The safety check still considers warnings outside the model shortlist. It checks the conditional clause, polarity, subject and escalation cues independently of the command. Ordinary shutdown steps and upgrade prohibitions can be relevant to an actual maintenance question. Explicit product metadata in review and recognizable model designations help narrow the request. Eligibility, language and cache synchronization precede this narrowing. Ranking uses frequency-weighted terms, adjacent words, headings, recent context and local cosine similarity. It retains the article identifier, title, breadcrumb and text as embedding input. Only changed passages need new vectors. Statement and procedure checks suppress incidental subsets, duplicate text, unrelated tasks and fragments. Explicit measurement and capability witnesses receive separate consideration for conflicts. The model still makes at most one structured selection. In the original extractive test mode no model output supplies answer prose. The default service now also accepts validated claim rewrites.

### Isolated Windows retest

Follow the [pilot update](#update-an-existing-windows-pilot) above. Verify the handoff SHA. Use the same installed local models and the pilot virtual environment. No model downloads, port changes, task changes, package upgrades or cache migration are necessary. Keep the Lumen workspace separate from any other collection. Run the unchanged Lumen HTTP checks first. Run the synthetic scale checks from the same checkout with Ollama available on loopback. The second command operates directly on the checked-out engine and a disposable SQLite database. It ignores the pilot cache and does not read a workspace. Each invocation starts cold. Repetitions reuse the temporary index.

```powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_chat_acceptance.py" --port 18775 | Out-String); Set-Clipboard -Value $result -AsOSC52
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_technical_acceptance.py" --ollama --repeat 3 | Out-String); Set-Clipboard -Value $result -AsOSC52
```

Expect 12 Lumen passes and 11 technical cases per repetition. Each of the six technical questions and S03 must show a completed chat call and actual model. Both positive safety cases bypass generation. Check each citation and the wording, especially around negation. PASS covers the synthetic checks only. For detailed metrics or a new local file with full answers use the following command.

```powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; & "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_technical_acceptance.py" --ollama --case T01 --case S01 --details --save "$p\technical-$([guid]::NewGuid()).json"
```

For an optional, separately authorized **isolated offline copy**, enable `KNOWLEDGE_DIAGNOSTICS=1` in the pilot knowledge service process environment before launch. With that copy running in a loopback review workspace including drafts, this command sends only the six generic questions over the existing review form. It does not send credentials to Ollama. The workspace may populate its own cache. Never point it at production. Restore the previous environment when finished.

```powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_technical_acceptance.py" --workspace 18775 | Out-String); Set-Clipboard -Value $result -AsOSC52
```

Use `--details` for JSON counters. Only `--save` writes questions, answers and cited sources. It requires a new file. Protect these files like the source collection, keep them outside the checkout and sync folders, and delete them after review. Never paste private answers into a remote service. The technical runner separates execution from semantic acceptance. Exit 0 means all synthetic checks passed, 1 means a failed check, 2 means execution or report failure, and 3 means manual review required. Workspace results always require review because their evidence differs. A successful HTTP request alone cannot pass. Missing diagnostics are marked explicitly.

### Reading the timings

Operator diagnostics are disabled by default. The review gateway adds initial snapshot time (`extraction_ms`), final snapshot time (`revalidation_ms`) and counts of incomplete PDF coverage, unavailable OCR, failed extraction and unavailable originals. Direct engine runs have no extraction phase. The reader gateway strips operator diagnostics. No persistent query logging is added.

- `retrieval_ms` includes snapshot chunking, embedding lookup, ranking, safety checks and answer assembly, excluding `generation_ms`. Its `semantic_ms` component includes chunking, cache synchronization, embedding and similarity. Timings overlap. Compare first and subsequent runs by language and scope.
- `passages`, `candidates` and `filtered` count input, ranked and shortlisted passages. On a safety path the last count is the number of applicable instructions. Rejection categories are events and can overlap. `path`, `safety_reason`, `abstention` and optional `conflict` distinguish deterministic decisions from model selection.
- `generation_attempted` and `generation_completed` track the local chat call separately from validation. `generation_model` comes from Ollama's response when available as a simple tag. Model residency is insufficient evidence. `embedding_requests` counts calls, including batches. Hits and misses count distinct passage keys. A warm unchanged collection normally needs one query embedding.
- The gateway still rereads the eligible snapshot and hashes attached originals for freshness. Rendering and extracted PDF pages use the existing in-memory caches. Packed vector reads, native dot products on Python 3.12+ and request-local term reuse reduce repeated work. Synthetic engine measurements cannot explain an entire Windows request. Check both filesystem phases and model timings before optimizing further.

These are conservative lexical heuristics. They can miss paraphrases, ambiguous model names, qualifications spanning headings or PDF pages, and unusual condition or negation syntax. Unsupported fragments and oversized procedures may be withheld. Inspect original warnings and any missing PDF coverage. Repeat the live tests before considering rollout.
