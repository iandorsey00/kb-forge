# Article-first Chat pilot

This Windows pilot is opt-in. The default remains `legacy`. Search, the published API, imports, backups and offline reading keep their existing formats. The service uses the installed local Ollama models and Python standard library. No migration or model download is needed.

## Update the isolated checkout

Follow the [existing isolation guide](chat.md). Use the pilot controller to stop only the pilot processes. Confirm that the checkout is clean, the remote is correct and the current branch is `feature/local-knowledge-chat`. Stop if these checks disagree with the handoff. Keep the prior revision for rollback.

~~~powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"
$py="$p\venv\Scripts\python.exe"
$run="$p\app\tools\kbforge_pilot.py"
Set-Location "$p\app"
git status -sb
git remote get-url origin
$previous=git rev-parse HEAD
git fetch origin feature/local-knowledge-chat
git merge --ff-only FETCH_HEAD
git rev-parse HEAD
& $py -m unittest discover -s tests -p "test_chat*.py"
~~~

Compare HEAD with the delivered SHA. Keep the separate loopback service port, reader and review secrets, collection path, draft setting and embedding database already configured by the pilot controller. Continue using qwen3.5:9b, qwen3-embedding:0.6b and context 8192. Use one service per collection and dedicated private local storage outside the collection, repository, web roots, backups and shared folders. Never expose Ollama or the knowledge service to employee browsers.

## Acceptance order

Run one worker at a time. Start with the legacy service and the fictional Lumen copy on port 18775. The Lumen runner uses the HTTP boundary. The direct suites create isolated synthetic SQLite indexes per run. They do not switch a running workspace's pipeline.

~~~powershell
& $py $run start --suite article --deterministic --repeat 3
& $py $run start --suite mixed --ollama --case T02 --case M02 --repeat 3
& $py $run start --suite mixed --ollama --repeat 3
& $py $run start --suite support --deterministic --repeat 3
& $py "$p\app\tools\kbforge_chat_acceptance.py" --port 18775 --repeat 3
& $py "$p\app\tools\kbforge_technical_acceptance.py" --ollama --repeat 3
& $py $run start --suite support --ollama --repeat 3
~~~

Expected counts are 33, 6, 24, 33, 36, 33 and 33 passes. Investigate failures before using private material. Compare the following runs against each other on the **same** article benchmark. A legacy failure on this additional layout stress test is useful baseline data. Record each ID and use a different ID for every configuration.

~~~powershell
& $py $run start --suite article --pipeline legacy --ollama --repeat 3
& $py $run start --suite article --ollama --repeat 3 --trace
& $py $run start --suite article --ollama --expand --repeat 3
& $py $run start --suite article --ollama --style natural --repeat 3
& $py $run results --id ARTICLE_ID --compare "$p\runs\LEGACY_ID" --json
& $py $run results --id ARTICLE_ID --case T01 --case Y2 --private
~~~

The additional suite includes altered manuals, mixed numbering, model suffixes and cross-section dependencies. Its deterministic provider uses constant vectors, usually chooses the leading result and proposes a false middle step. The evaluator checks target articles, required terms, source status, forbidden statements, order and per-line citation support. Manual review remains essential. Verified generation means an actual response from the configured provider. Simulated timings say nothing about Qwen inference speed.

### Step 96B retest

After the legacy gates above, run the following on the same isolated pilot with installed models. These are direct, fictional runs. The workspace and optional index can remain stopped. Use one command at a time.

~~~powershell
& $py $run start --suite article --ollama --case T02 --case M02 --repeat 3 --trace
& $py $run start --suite article --ollama --repeat 3 --trace
& $py $run start --suite article --ollama --expand --repeat 3 --trace
& $py $run start --suite article --ollama --style natural --repeat 3 --trace --continue-on-case-error
& $py $run results --id RUN_ID --case T02 --case M02 --private
& $py $run results --id RUN_ID --json
~~~

Use structured mode first. Expect both the published software procedure and the optional hardware method for its own model, with an unapproved draft notice. Verify all six repetitions and inspect sources. Keep the private evaluation on hold if grounding, visibility or procedure checks fail.

The selector still proposes the primary article. A bounded coverage pass can add one directly relevant unit from the authorized catalog for an explicit gap. The pass checks original documentary text, task, model and context cost. It can recover the specific missing statement after generation. A documented prerequisite must match product scope and precede the procedure. Unclear associations, long secondary manuals and unrecognized terminology can leave gaps. Coverage labels are heuristic signals. Verify them against the actual manual.

Natural mode previously used unconstrained lines beginning with a number. Empty content and the old UNKNOWN sentinel could both yield zero validated keys. The original Windows responses were unavailable. The new prompt asks for direct prose and binds each sentence to one string key. Multiple sentences can cite different evidence. There are no numeric section identifiers in that input. Structured mode retains compact groups. Both styles require independent validation. An explicit unknown stays an abstention. Malformed natural output can recover a single complete, anchored how-to unit under restricted conditions. This remains an ERROR in the benchmark even when the user receives a useful procedure. An invalid rewrite attached to a valid key can still be replaced with the original wording.

The optional --continue-on-case-error switch applies at start to direct benchmarks only and persists for resume. A completed response rejected by the writer parser can be recorded as ERROR while later cases proceed. Connection, authorization, configuration and provider failures still interrupt. Exit code 2 persists for any ERROR. Attempted counts cases reached, completed excludes ERROR and SKIPPED. Resume retries errors and skipped cases without regenerating completed cases.

Use the following diagnostic groups in local reports.

- requested_categories, primary_categories, uncovered_categories (before recovery), complementary_considered, complementary_accepted, complementary_categories and complementary_restored track the coverage decision. See rejected for rejected candidates and unverified_rewrite.
- original_selection_count, selection_outcome, selected_articles, evidence_keys, proposal_count, parsed_claims, invalid_claims, validated_keys and rendered_claims distinguish selector proposals, final context and answer recovery.
- response_completed indicates provider completion. generation_completed alone cannot establish factual validity. Inspect response_issue, completion_reason, documentary_fallback, verified_claims and documentary_claims. The provider may omit its stop reason.
- coverage_ms and recovery_ms are subsets of retrieval_ms. selection_prompt_eval_count and selection_eval_count cover the selector. prompt_eval_count and eval_count cover the answer. Verify query_calls, passage_calls, selection_calls, generation_calls and expansion_calls independently.

Use --trace only for authorized private review. The private report can show proposed_articles, selected, evidence and parsed proposals. It never needs raw model output or reasoning. Keep private reports outside shared locations.

### Mobile and recovery

Each command is one line. Use only authorized local devices. Avoid copying private answers to cloud services. Replace RUN_ID with the returned ID.

~~~powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_pilot.py" start --suite article --ollama --repeat 3 --trace --detach | Out-String -Width 240); Write-Host $result; Set-Clipboard -Value $result -AsOSC52
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_pilot.py" status --id RUN_ID | Out-String -Width 240); Set-Clipboard -Value $result -AsOSC52
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_pilot.py" results --id RUN_ID --case T01 --private | Out-String -Width 240); Set-Clipboard -Value $result -AsOSC52
~~~

Use `results --id RUN_ID` for a compact report, `--json` for redacted metrics, and `resume --id RUN_ID --detach` after an interruption on the same revision and settings. Include the same `--root` with every operation if customized. One operating-system lock protects each root. A detached child may still be terminated by a host SSH job policy. Completed cases survive. Exit 0 means successful checks or command, 1 failed expectations, 2 execution or incomplete run, 3 human review or abstention. The run directory contains private questions, expectations, answers and cited excerpts even when the terminal is redacted. Delete it after review according to local retention policy.

## Actual workspace comparison

Use a separate offline collection copy and a dedicated test process environment. Do not change production tasks, accounts, services or ports. Set these variables in the **pilot knowledge service launch environment**. A shell variable does not change a separately launched service.

~~~powershell
$env:KNOWLEDGE_PIPELINE="article"
$env:KNOWLEDGE_STYLE="structured"
$env:KNOWLEDGE_SYNTHESIS="1"
$env:KNOWLEDGE_EXPAND="0"
$env:KNOWLEDGE_DIAGNOSTICS="1"
~~~

In the pilot workspace environment optionally set `KBFORGE_CHAT_PROGRESS=1`. Restart only the isolated processes. Open `http://127.0.0.1:18775/chat` or the configured pilot address. The review form polls a random request ticket using the existing form token. It shows only observed stages. Short stages may be missed. Elapsed time remains available when polling is disabled. Cancellation invalidates late responses and checks for disconnection at stage boundaries. A model invocation in progress can finish. Only review can display the optional Performance panel.

For a controlled comparison, keep the same copy, models, document visibility and benchmark. Restart the pilot service with `KNOWLEDGE_PIPELINE=legacy`, then `article`. Repeat with `KNOWLEDGE_STYLE=natural` or `KNOWLEDGE_EXPAND=1` separately. Submit through the same form or run the workspace benchmark below. Compare successful warm answers separately from cold calls and abstentions. `warm_stages_ms` reports mean and P95 for answered cases with no passage embedding calls. This proxy cannot establish GPU residency. Reader responses omit operational metrics. `retrieval_ms` excludes expansion, selection and generation. `total_ms` at the gateway includes extraction and revalidation. The primary rank is one-based within the catalog. Stream ranks are lexical variants then semantic variants. Zero indicates absence. Full ordinal lists appear only in detailed diagnostics. Review `partial_context`, `reading_omitted`, `rejected`, `restored_steps` and `documentary_claims` before trusting apparent successes.

## Optional summary indexing

Leave the following settings unset for the first comparison. For a separate summary experiment, configure an absolute path to a **new** private SQLite file and a stable collection identifier on the article service. Use one worker service per file. Summaries are sensitive unencrypted derived documentation. Never use the embedding database or the published directory for this file.

~~~powershell
$env:KNOWLEDGE_SUMMARIES="$p\review-summaries.sqlite3"
$env:KNOWLEDGE_COLLECTION_ID="fictional-pilot-v1"
$env:KNOWLEDGE_INDEX_KEY=[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
~~~

Share the separate index key securely between the knowledge service and operator shell. Keep it out of the browser, repository, command history and reports. The service also needs its existing review key. In the operator shell use the same `KNOWLEDGE_PORT`, absolute `KBFORGE_CHAT_COLLECTION`, `KBFORGE_CHAT_DRAFTS` and `KBFORGE_CHAT_OCR` as the isolated workspace. Start with a fictional copy. These commands exercise review scope only. A published request cannot use this credential or partition.

~~~powershell
& $py $run index --control inspect
& $py $run index --control start
& $py $run index --control status
& $py $run index --control pause
& $py $run index --control resume
& $py $run index --control retry
& $py $run index --control inspect --language zh-CN
~~~

Start and resume read a fresh authorized snapshot, including PDFs, before returning background status. The service handles one job at a time. Status reports eligible, completed, pending, stale, sampled, failed, running, paused and last successful update in Unix seconds. Use inspect after restart or document changes for a fresh coverage calculation. Pause or cancel stops between calls. Resume after the current worker exits. Retry explicitly revisits failures after three failed passes. Run start again to rebuild stale entries. Verify that unchanged entries retain the same last update after a service restart. Compare the same questions with and without hints.

Only precomputed hints matching the current collection, scope, language, content, revision, attachment digest, publication status, prompt version and installed generation digest can participate. This includes a checksum on each hint. Superseded entries are pruned when synchronizing that partition. Ordinary Chat never generates summaries. A new snapshot can interrupt a stale job. A job waiting between articles yields to interactive requests. A summary already running can delay the next call. There is no automatic restart. If the whole SQLite file is unreadable, stop the pilot, move the summary file and any sidecars into secure quarantine, then rebuild. The embedding database remains independent.

## Private benchmark

Use a locally managed UTF-8 JSON array or JSONL file outside the checkout, one authorization scope per file. The following is fictional. The operator defines the actual cases. Optional strings in expectations are literal case-insensitive checks. Use opaque case IDs because compact reports show them.

~~~json
[
  {
    "id": "A01",
    "scope": "review",
    "language": "en-US",
    "question": "Which cable carries touch data?",
    "history": ["How do I connect my Kite K6?"],
    "accepted": ["CABLES"],
    "alternatives": ["SETUP"],
    "required": ["USB"],
    "steps": [],
    "order": [],
    "forbidden": ["factory reset"],
    "models": ["K6"],
    "uncertainty": false,
    "clarification": false,
    "abstention": false,
    "safety": [],
    "notes": "Confirm direction and model applicability by hand."
  }
]
~~~

Use `review` with a loopback workspace or `published` with the isolated reader and its current access policy. Use `en-US` or `zh-CN`. History contains up to four previous questions. Any accepted or alternative source can satisfy the source check. Use required terms, steps and safety phrases to check coverage and order for mandatory sequencing, including repeated actions. Omit source expectations for intentional abstentions. Clarification and uncertainty checks are approximate. FAIL means a check needs investigation. REVIEW requires human assessment even when every machine check passed. ABSTAIN records a withheld answer. Independently assess usefulness, correctness, applicability, omitted caveats and safety. Keep a held-out set. For blinded review export saved private reports locally, randomize their order and withhold the run IDs and diagnostics from the assessor.

~~~powershell
& $py $run start --workspace 18785 --benchmark "$p\private\cases.jsonl" --root "$p\private-runs" --repeat 1 --detach
& $py $run results --root "$p\private-runs" --id RUN_ID --compare "$p\private-runs\BASELINE_ID" --json
~~~

Detailed pre-validation review is optional. Generate a new independent random secret of at least 32 characters in `KBFORGE_EVALUATION_KEY` for the isolated workspace and authorized runner shell only. Add `--trace` to start. This sends the second secret through the existing loopback review form. The runner never writes credentials to the report. Use only a trusted verified pilot port. The service returns candidate IDs, selected IDs, documentary keys and bounded model claim proposals to that authorized run. No hidden reasoning is collected. Use `results --private` locally to see them. Published readers cannot request traces. Destroy reports and remove the temporary secret after review.

## Design and limits

Article mode preserves the original question, adds normalized and technical variants and optionally requests one short search phrase. Variants share a query embedding batch. Existing passage embeddings and bounded failure backoff are reused. The selector sees up to 15 distinct articles from fused rankings and protected stream winners. Optional summaries supply small lexical boosts and catalog hints. Long documents are sampled across their length for summarization. No generated hint becomes an answer source.

The writer gets the selected reading copy plus addressable original statements. Explicit support, procedure scope and emergency safety checks remain independent. Short, coherent sections can supply steps without repeating the query terms. For large documents whole groups compete for space. Partial context suppresses escalation. If the serialized prompt exceeds the byte estimate the duplicate reading copy can be dropped while retaining complete claim units. Oversized claim sets can abstain. Byte budgets approximate tokenization. Use Ollama's reported prompt count for measurements.

Structured generation uses key and text pairs. Natural comparison uses a prose-writing prompt and a single evidence-key namespace with an Ollama JSON envelope. Both retain the same conservative validation, fallback and server-owned citations. Neither proves semantic correctness. Aliases, conversational references, unmarked procedure boundaries, merged table cells, incomplete OCR and unlabeled equipment can remain ambiguous. Unsupported rewrites often revert to source wording. A selected article can still be wrong. Verify the original sources before advising a technician.

## Rollback

Pause summary work. Set `KNOWLEDGE_PIPELINE=legacy`, unset the optional summary, expansion, progress and evaluation settings, and restart only the isolated processes. For code rollback with a clean pilot checkout, stop the pilot and run `git switch --detach 6f059f27752c6ec5f9dd9e95a3f98056cd14720d`. Preserve the embedding cache. Securely remove the optional summary database and private run directories only when retention policy allows. Return with `git switch feature/local-knowledge-chat`. No article conversion, release or production task is involved.
