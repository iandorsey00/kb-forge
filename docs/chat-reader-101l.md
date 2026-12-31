# Step 101L · Windows validation of the Step 101K reader

Compare **A** (the rendered edition), **B** (the edition-2 control) and **C** (the opt-in edition-3 reader) in the same isolated checkout. Both readers use the edition-2 writer prompt and schema 1. Judge source integrity, model selection, application recovery and the technician's eventual decision separately. Keep automatic article selection off. No production update, reimport, model download, cache change or service installation is needed.

## Prepare once under the pilot account

Use the existing limited account that will run the worker, including when launching via the existing isolated scheduled task. Stage the checkout and create the result directories as that account. Leave an inaccessible elevated run intact and choose a fresh private location owned by the pilot account. Keep the checkout, handoff and results outside the collection, served paths, shared drives and backups. Run directories are **unencrypted**. A direct fictional run needs no workspace, credentials or private collection.

These are single-line PowerShell 7 commands. Adapt the pilot base directory, virtual environment and Pandoc directory to the existing layout. Replace the digest and full commit placeholders from the trusted delivery message before executing. Stop on any setup error or mismatch. Use a new destination for each delivery.

~~~powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $h="$p\Step101K"; $zip="$p\Step101K.zip"; $checkout="$p\kbforge-101k"
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne 'DELIVERED_ZIP_SHA256' -or (Test-Path -LiteralPath $h)) { throw 'Check package and destination' }; Expand-Archive -LiteralPath $zip -DestinationPath $h -ErrorAction Stop
$m=Get-Content -LiteralPath "$h\controller.json" -Raw -Encoding utf8 | ConvertFrom-Json; if ($m.commit -ne 'DELIVERED_SHA') { throw 'Wrong delivery' }
git clone --config core.autocrlf=false --single-branch --branch feature/local-knowledge-chat https://github.com/iandorsey00/kb-forge.git $checkout
Set-Location -LiteralPath $checkout -ErrorAction Stop; if ((git remote get-url origin) -ne 'https://github.com/iandorsey00/kb-forge.git' -or (git rev-parse HEAD) -ne $m.commit -or (git status --porcelain --ignored)) { throw 'Unexpected checkout' }
git switch --detach $m.commit
git fsck --full
~~~

If the authorized branch has since advanced, verify the delivery commit belongs to its history before checking it out in a fresh clone. Never reset an existing working copy. Set `$h` to the extracted directory containing `controller.json` and `verify_checkout.py`.

## Prepare each session or reconnect

Choose a fresh campaign root once and keep its exact path across reconnects. Also set PATH **inside** any existing limited worker process that starts Python. An interactive login's PATH may differ.

~~~powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $py="$p\venv\Scripts\python.exe"; $h="$p\Step101K"; $r="$p\reader-101l-runs"; Set-Location -LiteralPath "$p\kbforge-101k" -ErrorAction Stop
$env:PATH="$p\pandoc;$env:PATH"; $env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); $OutputEncoding=[Console]::OutputEncoding
& $py -V; (Get-Command pandoc -ErrorAction Stop).Source; pandoc --version
if ((git rev-parse HEAD) -ne 'DELIVERED_SHA' -or (git status --porcelain --ignored)) { throw 'Checkout changed' }; & $py -B "$h\verify_checkout.py"; if ($LASTEXITCODE) { throw 'Verification failed' }
$env:OLLAMA_LOCAL_PORT='11434'; $env:KNOWLEDGE_MODEL='qwen3.5:9b'; $env:KNOWLEDGE_EMBED='qwen3-embedding:0.6b'; $env:KNOWLEDGE_CONTEXT='8192'; $env:KNOWLEDGE_READER_VERSION='edition-2'
(Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags').models | Select-Object name,digest
~~~

Confirm PowerShell 7.6, Python 3.13, the existing Pandoc, both installed tags and the loopback-only Ollama instance with cloud disabled. Preserve the model digests for the comparison. The generation defaults above use temperature zero, thinking disabled, 768 output tokens and `KNOWLEDGE_TIMEOUT=120` seconds per provider HTTP operation. Keep the 1024-dimensional embedding configuration unchanged. The reader never calls embeddings. Direct assisted Ollama trials check the installed writer digest around each generation and on resumed generation. Those local tag checks are part of generation timing.

`KNOWLEDGE_READER_VERSION` accepts exactly `edition-2` (default when absent) or `edition-3`. An empty or unsupported value fails closed. An explicit direct `--reader-version` overrides a valid default for that run. Neither value enables review routes. Keep both independent feature switches off during the direct trials.

## Run A, B and C on matching fictional inputs

Launch **one line at a time**. Record its ID, wait for terminal status and read results before starting another. All lines use the installed Ollama configuration. Source-only runs issue zero provider calls. The assisted lines opt into parsed fictional proposal capture and continuation after individual completed malformed replies. Omit those two flags for the default stop-on-error and no-capture policy. Use `--deterministic` in place of `--ollama` for simulated plumbing checks only.

The original corpus retains the 39 Step 101 questions. Three repetitions produce 117 requests per arm. Check the previous Windows controls and inspect all regressions, including R03, R06, R10, R11, R18, R25 and R32.

~~~powershell
& $py -B tools/kbforge_pilot.py start --suite reader --corpus original --ollama --view source --reader-version edition-2 --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite reader --corpus original --ollama --view assist --reader-version edition-2 --repeat 3 --continue-on-case-error --capture-proposals --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite reader --corpus original --ollama --view assist --reader-version edition-3 --repeat 3 --continue-on-case-error --capture-proposals --detach --json --root $r
~~~

The separate challenge corpus has 39 development questions across 24 editions. Each view uses the same cases and language snapshots. The edition-2 control is expected to expose limitations. Retain all failures. To inspect order effects, alternate which reader runs first across fresh campaigns. Avoid concurrent writer loads.

~~~powershell
& $py -B tools/kbforge_pilot.py start --suite reader --corpus challenge --ollama --view source --reader-version edition-2 --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite reader --corpus challenge --ollama --view assist --reader-version edition-2 --repeat 3 --continue-on-case-error --capture-proposals --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite reader --corpus challenge --ollama --view assist --reader-version edition-3 --repeat 3 --continue-on-case-error --capture-proposals --detach --json --root $r
~~~

For a separate focused reproduction, add `--case K01` and use `--repeat 1` on the challenge start. Replaying a saved answer requires only `results`. A fresh start runs inference again when required. Retain the [existing regression commands](chat-reader-101h.md#gates-and-further-controls) and their own acceptance criteria.

## Monitor, detach and recover

A successful detached launch returns JSON with `id`, `attempt`, `acknowledged=true` and the initial `stage`. A 15-second acknowledgement deadline limits startup waiting. Save the ID even on `worker_unacknowledged`. Reconnect using that ID and check status before retrying. Confirm SSH disconnect survival on the actual host using a fictional run. An existing scheduled controller can run the same command in the foreground by omitting `--detach` if its job lifetime would terminate a detached child. Do not create or reconfigure tasks. Avoid PowerShell variables differing only in case, especially a numeric variable named `$last` alongside a `Last` switch.

~~~powershell
& $py -B tools/kbforge_pilot.py status --id RUN_ID --root $r --watch
& $py -B tools/kbforge_pilot.py status --id RUN_ID --root $r --json
& $py -B tools/kbforge_pilot.py results --id RUN_ID --root $r --json
& $py -B tools/kbforge_pilot.py cancel --id RUN_ID --root $r
& $py -B tools/kbforge_pilot.py resume --id RUN_ID --root $r --detach --json
~~~

- `status` returns zero when inspection succeeds. Poll while the stage is `preparing`, `connecting`, `running engine` or `waiting for workspace`. Stop polling on **complete, failed, canceled or interrupted**, even when the completed count is below total. `ready` precedes acknowledgement. A released worker lock with an unfinished active state reports interruption. `--watch` prints every five seconds and exits with the terminal code. Use a bounded controller deadline for startup and stale heartbeats.
- The live display gives suite, corpus, implementation, current ID, counts, elapsed time, actual progress age (`idle`), independent heartbeat age and ETA in HH:MM:SS or unknown. A live heartbeat with high idle time can mean extraction or a blocking call. The prior real first extraction took about 132 seconds. Case timeout defaults to 600 seconds, configurable with `--timeout` from 1 to 3600. Shorter transport deadlines still apply.
- Worker code **0** means all mechanical checks passed, **1** failed expectations, **2** error, incomplete, interrupted or canceled, and **3** human review or abstention. A technical private success normally returns 3. A detached launcher can return zero before the worker finishes. Read `stage`, `exit_code`, `evaluation_complete` and `counts` together. A finished loop with unsuccessful cases can have `evaluation_complete=true` and `stage=failed`. `results` returns the code for the selected rows.
- `completed` excludes ERROR, CANCELED and SKIPPED. Only direct fictional assisted runs may continue after a completed single-call malformed response, contradictory claims or invalid evidence. ERROR remains ERROR. Truncation, timeout, infrastructure, authorization, snapshot, version and call-integrity errors stop the run. No automatic inference retry occurs.
- One worker holds each root. `cancel` signals the named attempt only. Wait for terminal status. Resume preserves finished checks including FAIL and retries missing, canceled or error rows. Keep the same commit, interpreter, selected implementation, provider settings, workspace, authorization and snapshot. If version came from the environment, restore that exact value. A change of implementation requires a fresh start. Keep old runs readable with their own revision.
- Under `ROOT/RUN_ID`, `config.json` and `config.sha256` bind the configuration. `writer.json` records the direct Ollama writer marker when available. Atomic `state.json` and `case-NNNNNN.json` capture progress and current results. `attempt-*/` preserves previous attempts. Never discard evidence of an initial failure just because a retry succeeded.

## Read evidence and compare saved runs

Use the prior run **directory** as the comparison argument. Use the same corpus and repeat count for each pair. The following reads existing files without regeneration.

~~~powershell
& $py -B tools/kbforge_pilot.py results --id CONTROL_ID --compare "$r\SOURCE_ID" --root $r --json
& $py -B tools/kbforge_pilot.py results --id REVISED_ID --compare "$r\SOURCE_ID" --root $r --json
& $py -B tools/kbforge_pilot.py results --id REVISED_ID --compare "$r\CONTROL_ID" --root $r --json
& $py -B tools/kbforge_pilot.py results --id REVISED_ID --case K01 --root $r --json
~~~

Verify top-level `commit`, `corpus`, `view`, `reader_version` and **observed_reader_versions**. Require exactly `[2]` for B and `[3]` for C. Check every completed case's numeric `metrics.reader_version`, `prompt_version=edition-2` and `schema_version=1`. The historical mode label `synthetic` denotes direct fictional Ollama runs, `deterministic` denotes the simulator and `review` denotes HTTP. Verify provider identity independently.

Each occurrence pairs by case ID and a digest over article, revision, language, question, prior questions, explicit section and authorized snapshot. When both runs generated, model name, context and saved tag marker must agree. Workspace runs lack a direct writer marker, so retain the independent installed tag check. Require every row to be matched. Summary exports lack the full trial digest. Historical evidence without verified revision and authorization stays unpaired. `answer_changed` compares only assisted answers. `delta_ms` is restricted to matching first/repeated state, passing or review status, classification and writer count.

- `latency_ms` reports sample count, mean, median, P95 and maximum. `first` is the first measured request per language per worker attempt. `repeat` describes later requests. Neither confirms GPU residency. Compare cited answers separately from source views, safety stops, abstentions, errors and no-writer results. Some groups overlap. HTTP wall timing includes processing and transfer. Measure visible rendering and human decision time separately.
- Require zero embedding, query, passage, selector, expansion, summary and reconciliation calls for every pin. Require zero generation for source and at most one generation for assistance. Review `preflight`, `coverage`, `limitation`, budget and span counts, `response_issue`, `relevance_reason`, `selection_withheld`, `recovered`, `restored_steps`, `verified_claims` and citations separately. The challenge aggregates final mechanical `assessments` separately from `writer_assessments`. Recovery can rescue the display after a defective proposal. Semantic usefulness remains REVIEW.
- Check source availability, product scope, action order, omitted dependencies, numerical and directional fidelity, explicit limitations and authorized escalation against the originals. Stop progression on any critical safety, provenance, authorization, applicability or consequential-action failure. Retain unsuccessful cases and investigate before private evaluation.

## UTF-8 and iPhone reporting

Prefer the UTF-8 files over native terminal text conversion. The first line displays and copies a **sanitized** summary via OSC52 in a supported ShellFish terminal. Use opaque IDs only. The second loads paired metrics locally. Check the fresh ASCII acknowledgement before reading because results can return a valid failure report with nonzero status. Repeat exports replace the corresponding report, leaving case checkpoints intact.

~~~powershell
$run='REVISED_ID'; $a=(& $py -B tools/kbforge_pilot.py results --id $run --root $r --utf8-report | ConvertFrom-Json); if ($a.id -ne $run -or $a.saved -ne 'summary.txt') { throw 'Report missing' }; $result=Get-Content -LiteralPath "$r\$run\summary.txt" -Raw -Encoding utf8 -ErrorAction Stop; Write-Host $result; Set-Clipboard -Value $result -AsOSC52
$run='REVISED_ID'; $a=(& $py -B tools/kbforge_pilot.py results --id $run --compare "$r\CONTROL_ID" --root $r --json --utf8-report | ConvertFrom-Json); if ($a.id -ne $run -or $a.saved -ne 'summary.json') { throw 'Report missing' }; $report=Get-Content -LiteralPath "$r\$run\summary.json" -Raw -Encoding utf8 | ConvertFrom-Json; $report | Select-Object commit,reader_version,observed_reader_versions,matched,outcomes,assessments,writer_assessments
~~~

For explicit **local inspection only**, read one saved case. Direct fictional proposals exist only when captured. The private file can contain questions, original HTML, edition identities, quotations, omissions, triggers and documentary keys. Keep it off clipboard and out of reports. Treat its text and HTML as untrusted. Inspect escaped JSON or filter terminal controls before display. Verify `标定 · ±0.4 mg 20 °C 2–5 → [1]` and repeated indented steps locally without double decoding.

~~~powershell
$run='REVISED_ID'; $a=(& $py -B tools/kbforge_pilot.py results --id $run --case K01 --root $r --private --utf8-report | ConvertFrom-Json); if ($a.id -ne $run -or $a.saved -ne 'private.json') { throw 'Report missing' }; $detail=Get-Content -LiteralPath "$r\$run\private.json" -Raw -Encoding utf8 | ConvertFrom-Json
$detail.results | ForEach-Object { Write-Host ($_.result.answer -replace '[\p{Cc}\p{Cf}-[\n]]','�'); Write-Host (($_.result.trace.proposal | ConvertTo-Json -Depth 6) -replace '[\p{Cc}\p{Cf}-[\n]]','�') }
~~~

## Authorized isolated HTTP comparison

Proceed only after fictional review and explicit local authorization. Use an approved isolated snapshot, exact absolute collection root, separate private results root and a benchmark **outside Git**. The [fictional UTF-8 template](reader-benchmark-example.json) and [field definitions](chat-reader-pilot.md#private-workspace-runs) apply. Only article, revision, language, question, question history and optional exact section enter the reader. Expected labels, order, conditions, forbidden claims and human review fields stay with the evaluator. Use no identifying text in case IDs. Keep `--corpus`, `--capture-proposals` and error continuation off HTTP runs.

Use three separate pilot consoles prepared as above. Reuse the existing process-specific secret injection. The workspace and service share `KNOWLEDGE_REVIEW_KEY`. Only the workspace and authorized runner receive a distinct `KBFORGE_EVALUATION_KEY`. Use independent high-entropy keys of at least 32 characters. Keep published and index keys separate. No keys in arguments, logs, browser JavaScript or clipboard. Preserve existing isolated OCR, collection, vector and summary settings. Keep `KNOWLEDGE_PIPELINE=legacy`, provider `ollama`, drafts off unless expressly authorized and loopback ports free.

First choose the same edition in **both** server consoles. Start the knowledge service in one and the matching workspace in the other. Replace the example collection directory with the exact approved copy. `KNOWLEDGE_PORT` defaults to 8777 and `KBFORGE_CHAT_TIMEOUT` to 300 seconds. Both reader switches default off.

~~~powershell
$env:KNOWLEDGE_READER_VERSION='edition-2'
$env:KNOWLEDGE_READER='1'; $env:KNOWLEDGE_PORT='18777'; $env:KNOWLEDGE_PIPELINE='legacy'; & $py -B -m local_knowledge
$collection="$p\private\approved-copy"; $env:KBFORGE_CHAT_COLLECTION=$collection; $env:KBFORGE_COLLECTION_SCOPE=$collection; $env:KBFORGE_RECENT_COLLECTIONS="$p\private\recent-101l.json"; $env:KBFORGE_CHAT_READER='1'; $env:KNOWLEDGE_PORT='18777'; & $py -B -m kbforge $collection --port 18775
~~~

The runner obtains the review form token from `GET /chat` and posts the matching Origin and `X-KB-Chat: 1` to `/chat/reader`. The private form uses protocol 1, the evaluation credential, article and revision. The edition-3 client also sends `reader_version=edition-3`. An absent field selects only edition-2. The workspace negotiates the configured revision with `/v1/reader` and verifies the returned identity. Browser requests use an opaque locator bound to the configured implementation. Reopen the article after switching. A stale locator or mismatched version fails closed. The published interface has no private pinning.

In the runner console start the control views, one at a time. Keep the same benchmark bytes throughout.

~~~powershell
$r="$p\private\reader-101l-runs"; $b="$p\private\reader.jsonl"
& $py -B tools/kbforge_pilot.py start --suite reader --workspace 18775 --benchmark $b --view source --reader-version edition-2 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite reader --workspace 18775 --benchmark $b --view assist --reader-version edition-2 --detach --json --root $r
~~~

After the controls finish, stop only these two isolated foreground processes. In each server console run the following line, then repeat the corresponding service or workspace start command above. Keep all other settings and the collection path unchanged.

~~~powershell
$env:KNOWLEDGE_READER_VERSION='edition-3'
~~~

Run C from the runner console. Reverify source identity with the new deployment when comparing historical results.

~~~powershell
& $py -B tools/kbforge_pilot.py start --suite reader --workspace 18775 --benchmark $b --view source --reader-version edition-3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite reader --workspace 18775 --benchmark $b --view assist --reader-version edition-3 --detach --json --root $r
~~~

Apply the same saved-run comparison commands. Reuse prior results only after verifying current authorization, article, revision, language, question history, snapshot, extraction settings and model identity. A changed authorization scope, missing historical digest or unverified edition disqualifies a match. Keep the historical Step 100B answers descriptive where edition identity is unknown. Use a fresh control if needed. Grade decision correctness, missing prerequisites, human authority, uncertainty and time to a correct next action using the [counterbalanced worksheet plan](chat-reader-pilot.md#counterbalanced-independent-evaluation). Keep private findings and all raw results local.

## Restore the pilot

Stop only the isolated processes. For the previous reader, reset the version in both server consoles and launch the same two commands. For ordinary Chat only, disable both switches and use the prior pilot launch configuration. No persistent data conversion is required.

~~~powershell
$env:KNOWLEDGE_READER_VERSION='edition-2'
$env:KBFORGE_CHAT_READER='0'; $env:KNOWLEDGE_READER='0'
~~~

For a full code rollback use a separate clean checkout at the Step 101G SHA, preserving all current work, run directories, models, caches and collections. With workers stopped in the verified clone, the following creates a separate detached worktree for the prior pilot.

~~~powershell
git worktree add --detach "$p\kbforge-101g-rollback" 9b11d9cedcbcfb0c0b5d983f0e49c90f89a89f5d
~~~

Retain local trial data under the approved retention policy. Remove only finished private experiment folders when authorized. No installed service, task, credential, permission, firewall, publication or production change is part of this procedure.
