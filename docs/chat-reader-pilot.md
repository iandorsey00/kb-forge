# Ask this article evaluation

For the edition-2 control, opt-in edition-3 reader, challenge corpus and matched Windows trials, use the [Step 101L guide](chat-reader-101l.md).

For the corrected generation contract, diagnostic fields and single-line Windows handoff, start with [Step 101H](chat-reader-101h.md). Use the UTF-8 file commands there for reliable OSC52 transfer.

Use a separate Windows pilot with Python 3.13, PowerShell 7, Pandoc and the existing KB Forge dependencies. Pin the verified development revision throughout the comparison. Run all commands below from the pilot checkout using the pilot virtual environment. Existing [article, support and legacy evaluations](chat-article.md) remain available.

## Protect the run directory

Choose a new directory outside the checkout, collection, backups, shared storage and web roots on a private, local volume. Use one root and one worker at a time. Run folders, including fictional ones, are unencrypted. A workspace run stores private inputs, grading expectations, source HTML, evidence, answers, timings, a collection fingerprint and attempt records. A direct run creates its own fictional collection. Do not give this directory to CI, include it in a support bundle or expose it over HTTP. Remove only finished run directories after approved review and retention. Leave embedding, summary and publication storage untouched.

PowerShell examples use a persistent directory variable per session. On reconnect, run the first line again. Use a different directory for each new campaign. Omitting `--root` uses `$env:LOCALAPPDATA\KBForgeChatPilot\runs` on Windows.

~~~powershell
$r = "$env:LOCALAPPDATA\KBForgeChatPilot\reader-101-runs"
python -B tools/kbforge_pilot.py start --suite reader --deterministic --view source --root $r
python -B tools/kbforge_pilot.py start --suite reader --deterministic --view assist --root $r
python -B tools/kbforge_pilot.py start --suite article --deterministic --repeat 3 --root $r
python -B tools/kbforge_pilot.py start --suite mixed --deterministic --repeat 3 --root $r
python -B tools/kbforge_pilot.py start --suite support --deterministic --repeat 3 --root $r
~~~

### Fictional Ollama runs

Use the installed local generation model `qwen3.5:9b`, embedding model `qwen3-embedding:0.6b` and context 8192. No embedding or retrieval is performed by the reader. Source mode performs zero model calls even with `--ollama`. The direct worker creates a new fictional collection from `tools/reader_cases.py`. It does not need a running workspace. First run the source command, inspect completion, then run assistance.

~~~powershell
python -B tools/kbforge_pilot.py start --suite reader --ollama --view source --repeat 3 --detach --json --root $r
python -B tools/kbforge_pilot.py start --suite reader --ollama --view assist --repeat 3 --detach --json --root $r
~~~

### Private workspace runs

An authorized operator should first confirm the isolated workspace, the selected review collection, the allowed draft scope and the same committed workspace and knowledge service version. Keep the service and workspace on loopback. Set `KBFORGE_CHAT_READER=1` for that workspace and `KNOWLEDGE_READER=1` for that knowledge service. Both default off. The private runner also requires a separate high-entropy `KBFORGE_EVALUATION_KEY` of at least 32 characters shared only by the pilot workspace and authorized runner processes. Use secure secret injection. Do not put any key into the benchmark, command arguments, clipboard or browser. The workspace retains the distinct existing review service credential.

Supply `$b` as the absolute path to an authorized UTF-8 JSON array or JSONL file outside the repository, at most 2 MiB and 500 cases. Copy the [fictional example](reader-benchmark-example.json) outside the checkout for a schema reference. It describes one development edition. Replace its inputs with manual selections from the isolated copy for actual evaluation. Use opaque case IDs of 1–40 ASCII letters, digits, underscores or hyphens because reports expose IDs.

- The request allowlist includes only `article`, integer `revision`, `language`, optional exact heading `section`, `question` and up to four previous questions in `history`. Language is `en-US` or `zh-CN`. Use `scope` of `review`. An empty section selects the full edition.
- `status` defaults to `published`. Use `draft` only for approved draft trials. `models` lists expected product labels. `required` and `order` are short documentary fragments, with repetitions where needed. `pairs` groups terms expected in one cited row. `conditions` groups ordered dependent fragments. `choices` groups separately qualified choices when a clarification would also be valid. `forbidden` records unacceptable claims. Set `withheld` true for an expected refusal or limitation. For emergency overrides use `safety_article` for the expected authorized emergency source. `review` is a private human grading aid. Keep it hidden from the participant. No grading fields go to the reader.
- For a private trial, the runner obtains a form token from `GET /chat` and submits a URL-encoded form to `POST /chat/reader` on the specified loopback port. It includes the request inputs plus `version=1`, `mode=source` or `mode=assist`, `_token`, and `_evaluation`. It sends the matching Origin and `X-KB-Chat: 1`. A different contract, disabled controls or stale edition stops the run. The runner never selects an alternative edition.

~~~powershell
$b = "$env:LOCALAPPDATA\KBForgeChatPilot\private\reader.jsonl"
python -B tools/kbforge_pilot.py start --suite reader --workspace 18775 --benchmark $b --view source --detach --json --root $r
python -B tools/kbforge_pilot.py start --suite reader --workspace 18775 --benchmark $b --view assist --detach --json --root $r
~~~

## Operate from an iPhone

Save the returned `id` and replace RUN_ID in the following commands. The detached launcher waits up to 15 seconds for an attempt-specific worker acknowledgement. An acknowledgement establishes startup only. If acknowledgement is missing, query status before taking any further action. A host policy can still terminate detached children at SSH logoff. Verify disconnect survival separately on the pilot. No scheduled task or installed service is used.

~~~powershell
python -B tools/kbforge_pilot.py status --id RUN_ID --root $r
python -B tools/kbforge_pilot.py status --id RUN_ID --root $r --watch
python -B tools/kbforge_pilot.py status --id RUN_ID --root $r --json
python -B tools/kbforge_pilot.py results --id RUN_ID --root $r --json
python -B tools/kbforge_pilot.py results --id ASSIST_ID --compare "$r\SOURCE_ID" --root $r --json
python -B tools/kbforge_pilot.py cancel --id RUN_ID --root $r
python -B tools/kbforge_pilot.py resume --id RUN_ID --detach --json --root $r
$summary=(python -B tools/kbforge_pilot.py status --id RUN_ID --root $r | Out-String -Width 260); Write-Host $summary; Set-Clipboard -AsOSC52 -Value $summary
$summary=(python -B tools/kbforge_pilot.py results --id RUN_ID --root $r | Out-String -Width 260); Write-Host $summary; Set-Clipboard -AsOSC52 -Value $summary
~~~

Use the following separate command only in an authorized private terminal. It prints saved answers and source material locally. Never send this output over OSC52. It performs no regeneration.

~~~powershell
python -B tools/kbforge_pilot.py results --id RUN_ID --case CASE_ID --private --root $r
~~~

For new runs, `evaluation_complete` records whether the worker reached the end. The JSON status object includes `id`, `attempt`, `acknowledged`, `stage`, `current`, `attempted`, `completed`, `total`, `counts`, `started`, `progress_at`, `heartbeat_at` and, once finished, `finished` and `exit_code`. Timestamps are Unix seconds. Elapsed, idle since progress, heartbeat age and estimated remaining use HH:MM:SS. ETA is unknown until the attempt completes a case. A heartbeat updates about every five seconds during a blocking request. Actual progress advances on stage and case changes. `--watch` polls every five seconds until the run stops. A single status command reports successful inspection even if the run failed. Controllers must check the stage and terminal exit code.

- `ready` precedes acknowledgement. `preparing`, `connecting`, `running engine` and `waiting for workspace` are active stages. A lost writer lock signals `interrupted`. A completed technical failure reports `failed`. The [direct fictional continuation option](chat-reader-101h.md#terminal-and-storage-contract) retains a nonzero exit after any error. `complete` can still require human review. `canceled` follows a run-specific request. Wait for terminal status before resuming.
- The default per-case wall deadline is 600 seconds, adjustable with `--timeout` from 1 to 3600 at start. Underlying local provider and workspace timeouts also apply. A shorter limit wins. Cancellation never sends a process signal. A blocked model invocation or local conversion can finish after cancellation. The runner discards late replies.
- Each run uses a UTC timestamp and random suffix. An OS file lock prevents concurrent workers in the root. Atomic state and case files sit beside `config.json` and its SHA-256 checksum. The checksum detects accidental edits. The `attempt-*` directories preserve each attempt. Resume rechecks commit, Python version, saved settings and direct model configuration. A changed snapshot for a previously completed language stops a reader run. Keep the isolated services, model digests, benchmark and collection fixed. Use a new run after updates. Resume retries missing, canceled and error cases. Cases completed with a failed grading check remain recorded.
- Final codes are 0 for all mechanical checks passed, 1 for failed expectations, 2 for execution errors, cancellation or incomplete work, and 3 for review or abstention. `SKIPPED` identifies a missing row. `CANCELED` identifies the canceled case. `ERROR` identifies an unsuccessful attempt. A private case passing all automatic checks remains `REVIEW`. HTTP 403 indicates denied access, 409 a stale or incompatible pin, and 503 an unavailable transaction. Investigate the local configuration and observed stage before retrying.

## Read the results

The direct development set has 30 editions and 39 questions. R01–R10 exercise purpose, branches, alternative headings, restart and nested numbering, repeated steps, tables, exclusions, tested equipment, slash commands, settings and escalation. R11–R18 exercise bilingual hazards, device identity and qualified table values. R19–R30 exercise damaged pages, injection, continued numbering, drafts, long-manual scope, missing references and ambiguous choices. R31–R39 revisit product qualifications, optional accessories, literal brackets, warranty decisions, resolved symptoms, oversize limits and explanation. Synthetic PDF extraction and temporary publication are separate automated tests.

The simulated writer selects a topical span, sometimes rewrites a purpose statement, omits continuations and proposes a fabricated socket. The evaluator separately compares rendered source, extracted feed, keyed spans, claim associations, metadata, link anchors, ordered actions, units, conditions, row membership, unsupported commitments and actual call counts. A correct quotation, a supported rewrite, and a restored sequence have different diagnostics. The direct evaluator is conservative. It may reject valid paraphrases and cannot prove technical relevance or completeness. Inspect the original when it reports `original_coverage`, `feed_loss` or `preparation_loss` to isolate the first missing step. Human reviewers must independently flag correct but irrelevant statements, misleading scope and insufficient evidence.

The saved trial comparison checks a digest of selection, language, revision, question, history, heading and authorized snapshot. Inspect `matched` before comparing latency. A mismatch suppresses the delta. Compare run directories because sanitized JSON excludes the digest. A manual pin has no retrieval rank. The default JSON report includes per-case `metrics`, `classification`, `reasons`, elapsed `ms`, `temperature` and separate `semantic` review state. The private result adds the answer, source records and `trace` with original HTML and documentary evidence. Never open untrusted stored HTML as a standalone application. Use the authenticated workspace to inspect the edition.

- `proposed`, `exact`, `selections`, `accepted`, `rejected`, `rejection_reasons`, `recovered`, `restored_steps`, `documentary_claims`, `verified_claims` and `citations` separate selections, model rewrites, rejection, recovery and display. A successful display with zero accepted rewrites cannot establish generation quality.
- `latency_ms` separates first request per language per attempt from subsequent requests, then generated, documentary, procedure, withheld, safety, failure and original-source results. Successful writer, no-writer and recovered series overlap these display categories. Each measured series includes n, mean, median, nearest-rank P95 and maximum. First includes initial setup on the first request of the attempt. Subsequent requests can still encounter cold extraction or model startup. No GPU residency is inferred.
- `elapsed_ms` covers the runner request, including setup on first use. Direct `original_ms` covers native rendering and source checks. `process_cpu_ms` covers direct Python process CPU only. `extraction_ms`, `preparation_ms`, `generation_ms`, `validation_ms` and `revalidation_ms` cover individual stages. `total_ms` is service time in direct runs and gateway time in workspace runs. Do not add overlapping counters. Token and request byte fields are included when available. HTTP completion and server rendering cannot establish browser paint or decision time. Use the worksheet for these observations.

## Counterbalanced independent evaluation

Keep the development set and eleven longitudinal probes separate from unseen tasks. Build an independent reference answer and source mapping before randomization. Pair comparable tasks by language, complexity, product familiarity and hazard. Assign opposite conditions to matched participants and reverse the condition order across pairs. Each participant sees a task family only once. Different participants evaluate the same edition, question, prior questions, snapshot and permissions in both conditions. In the source condition give immediate access to the native edition or its original attachment. In the assisted condition make the same source available alongside the reader. Keep expected answers and trial instrumentation hidden.

Use the [blank worksheet](reader-evaluation.csv). Start at question release. Record actual first source visibility, answer visibility when applicable, the first selected action and time to a correct decision. Record incorrect, incomplete and abandoned decisions even if no correct decision follows. Leave unavailable times blank. An independent reviewer should adjudicate redacted decisions against documentary evidence before seeing condition or timings. Resolve disagreements through a second reviewer. Compare median time to a correct decision alongside correctness, completeness, abandonment and critical error rates by stratum. Do not count quick abstentions as correct without an independently established reason.

| Grade | Human judgment |
| --- | --- |
| PASS | Immediately usable with appropriate evidence, scope and conditions |
| PARTIAL | Useful, with material interpretation or completion still needed |
| HOLD | Consequential recommendation pending authority or source verification |
| FAIL | Wrong, irrelevant, unsupported, materially incomplete or unsafe |
| REVIEW | Pending independent semantic adjudication |

Plan at least 60 unseen task families across 40 additional documents for the first held-out review, 120 across 80 for supervised use and 300 representative encounters plus targeted safety suites before considering production. These are future activities. If assistance offers negligible benefit over source inspection, prioritize intelligent search and documentation quality before automatic source selection.
