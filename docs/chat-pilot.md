# Grounded Chat pilot

Use the [Windows update and rollback steps](chat-reliability.md#update-an-existing-windows-pilot) with the isolated pilot checkout. A [new pilot](chat.md) needs separate collection and cache paths. Keep both services on loopback. Use the pilot account and leave any production launcher and credentials alone. Update both pilot processes together. No new package or model is required.

The [technical assistance extension](chat-support.md) adds a separate eleven-case support suite and private product terminology. The eight-case suite below remains available as the default.

## What to verify

The previous instrumented run at `0805b27` reached generation on eight of eight questions. Human review found three partial answers, three failures and two abstentions. The older acceptance suites passed on that host. These observations motivate the following separate checks.

1. Start only the existing test workspace and service on the fictional Lumen copy. For counters, set `$env:KNOWLEDGE_DIAGNOSTICS='1'` in **the pilot knowledge service process environment before startup**. Omit it for normal use. The reader strips the detailed counters. The runner cannot enable server diagnostics or select a remote model.
2. Run the original exact-quotation evaluators. Expect 12 Lumen passes and 33 technical passes with 21 confirmed generations across three technical repetitions. Lumen goes through the review HTTP boundary. The technical runner creates a disposable index with synthetic data. Neither score verifies free-form answer quality.
3. Run the separate synthesis evaluator against the same installed local models. It exercises the checked-out engine directly with long fictional manuals and over 1,650 passages, including near duplicates. Each new run has a separate SQLite cache. The first question includes indexing, subsequent questions and repetitions reuse it. Expect 24 automated passes with 24 confirmed generations for three rounds. Review wording and qualifications manually as well.
4. On an independently authorized isolated test copy, exercise the full review HTTP path with the eight generic prompts. Inspect the selected evidence, unsupported details, qualifications, drafts and source links. An HTTP success alone never scores PASS. Do not send private reports to external services.

Run from the pilot account with PowerShell 7. Check each result before continuing.

~~~powershell
$p = "$env:LOCALAPPDATA\KBForgeChatPilot"
$py = "$p\venv\Scripts\python.exe"
$runner = "$p\app\tools\kbforge_pilot.py"
& $py "$p\app\tools\kbforge_chat_acceptance.py" --port 18775
& $py "$p\app\tools\kbforge_technical_acceptance.py" --ollama --repeat 3
& $py $runner start --ollama --repeat 3 --detach
~~~

Save the printed ID. For Triple Tap the same launch fits on one line.

~~~powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_pilot.py" start --ollama --repeat 3 --detach | Out-String); Set-Clipboard -Value $result -AsOSC52
~~~

Replace RUN_ID below. Substitute `results` for `status` to copy the compact summary.

~~~powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_pilot.py" status --id RUN_ID | Out-String); Set-Clipboard -Value $result -AsOSC52
~~~

## Inspect or resume

~~~powershell
$id = "RUN_ID"
& $py $runner status --id $id
& $py $runner results --id $id
& $py $runner results --id $id --json
& $py $runner results --id $id --private | Set-Content -Encoding utf8 "$p\runs\$id\review.json"
& $py $runner results --id $id --compare "$p\runs\EARLIER_ID"
& $py $runner resume --id $id --detach
~~~

- Without `--detach` the worker reports each completed case. Detached launch reports the ID only. Use status for stage, case, count and elapsed time since this attempt started. A host may stop detached children at SSH logoff. If status says interrupted or stays ready, resume on the same commit and environment. Keep the checkout clean and the pilot snapshot and models fixed across attempts. A terminated in-flight case may need to run again. Completed case files survive interruptions. Run a new ID after changing models, collections or code.
- A single writer holds an OS lock per run root. Use the same root for all commands. The default is `%LOCALAPPDATA%\KBForgeChatPilot\runs` on Windows or a KBForgeChatPilot folder under home without LOCALAPPDATA. Override with `--root PATH` outside the checkout on a local, unsynced volume private to the pilot account. Restrict directory permissions and backups. Each run contains private configuration, atomic state and individual JSON case files with questions, answers and evidence, plus a synthetic cache in direct mode. No workspace credentials or form tokens are saved. Remove only the finished run directory after permitted review. Never commit these files.
- `--json` emits one JSON document with counters and outcomes. `results --private` adds source text and questions. Compare accepts another run directory, a JSON array or a JSON object with a results array keyed by case id. It reports prior outcomes, time delta from that case's previous mean in milliseconds and whether answer text changed when available. Compare like prompts, language, hardware and cache state. Review changed meaning manually. The commit identifies the runner checkout. Verify the workspace and service launch the same revision separately.
- Exit 0 indicates successful launch/status or all checks passed. Exit 1 means a failed semantic check. Exit 2 covers unavailable runs, lock contention, a request error or skipped work. Errors halt the run. Resume retries errors and unfinished cases. Exit 3 covers human review or abstention. Latency includes completed requests, including cold indexing. Inspect individual rows to separate warm requests. The direct test excludes gateway and document extraction time.

### Review workspace probe

~~~powershell
& $py $runner start --workspace 18775 --brand Oriole --detach
& $py $runner start --workspace 18775 --case T05 --repeat 3
~~~

Run each separately, after the previous worker finishes. Use a generic brand if shell history is shared. M01 and M02 add the supplied brand to power and sharing. T01, T02, T03, T04, T05 and T07 cover power, casting, HDMI with touch, touch USB purpose, wireless networking and audio. Each request starts with empty history. Use `--case` repeatedly to select individual cases. Workspace answers are REVIEW, ABSTAIN or ERROR. Check each source against its answer and ensure no unrelated changes to factory, power, firmware or administrator settings appear. Inspect unresolved items and PDF coverage separately.

## How the answer is bounded

A large heading used to qualify neighboring procedures. Expanding a parent to recover a prerequisite could then bring every instruction back. The service now separates inline subheadings, rebuilds wrapped fragments and checks the operation and product at the statement level before selection. The model sees only eligible choices. Conditions, recognized warning dependencies and ordering survive rendering. Applicable stop conditions still take precedence. Search mode intentionally shows broader passages.

The default Ollama path requests one structured completion with evidence IDs and corresponding sentence rewrites. The server owns source numbers, original excerpts, draft notices, model labels, clarification and ordering. Only tightly constrained paraphrases survive verification. Changed quantities, units, polarity, qualifiers and unrecognized transformations fall back to the authorized span. Invalid selections cannot create a citation. This favors fidelity over fluency and can still miss synonyms, references across pages, unlabeled models, conditional exceptions and ambiguous tasks. Neither the lexical filters nor a passing evaluator prove semantic correctness. Check the actual device, edition and procedure before acting.

To isolate generation behavior set `KNOWLEDGE_SYNTHESIS=0` in the pilot knowledge service and restart just that process. Remove the override to restore synthesis. The two original evaluators explicitly request extractive mode. The new direct Ollama suite explicitly requests synthesis.

## Diagnose indexing

An interrupted batch in the old engine abandoned every later batch. A controlled refusal at passage 1,685 of 2,224, starting with 1,060 cached vectors, reproduced the observed recurring 1,684 hits and 540 misses. This demonstrates a mechanism. The original provider failure on the Windows host remains unknown. Healthy entries now persist independently. Input refusals trigger bounded splitting. An incomplete response is never guessed into alignment. Model or transport failures can still cause lexical fallback.

- Compare `distinct_keys`, `vectors_loaded`, validated `cache_hits`, initial `cache_misses`, `vectors_saved` and remaining `vectors_unresolved`. Check `invalid_vectors`, `invalidation`, `batch_failures`, `semantic_failure` and `fallback`. On a stable warmed snapshot with SQLite and healthy models expect zero misses, zero passage calls and one query call. Changed headings or boundaries can require a one-time refill. A permanently refused input remains unresolved.
- Inspect `query_calls`, `passage_calls`, actual Ollama `embedding_requests`, generation attempt/completion, reported model, `path`, `abstention` and rejection counts. Distinguish empty scope, no topic match, unknown model, rejected candidates, insufficient selected evidence and missing PDF coverage. With no diagnostics some causes are indistinguishable.
- `total_ms` at the workspace includes both snapshot checks. `semantic_ms` is part of retrieval. Do not sum overlapping timings. The previous host measured 129 seconds of extraction in a 142-second cold request and roughly 1.4 seconds per warm filesystem pass. PDF and render caches are in memory. Both scans and original-file hashes remain necessary for freshness here. No collection is indexed on startup. Use Find passages to warm an authorized edition on demand. Cancel stops the browser wait and rejects late replies. Disconnect checks can stop work between stages and batches. An active model call or PDF operation can still finish.

## CI

Development pushes to `feature/local-knowledge-chat` run Windows Server 2022 with Python 3.13 including browser tests. Superseded pushes can be canceled. PRs, main, release branches and other existing full checks keep the five environments. Require a complete pre-merge run. To request all five explicitly from an authenticated checkout use the following command.

~~~powershell
gh workflow run acceptance.yml --ref feature/local-knowledge-chat -f full_matrix=true
~~~
