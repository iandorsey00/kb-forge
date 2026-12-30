# Local technical assistance pilot

Use a separate, authorized pilot checkout, service, collection, export directory, vector cache and run directory. Follow [installation and isolation](chat.md) or [update and rollback](chat-reliability.md#update-an-existing-windows-pilot). No new Python package, model, author metadata or publication API is required.

## Windows update

Stop only the pilot workspace and knowledge service using their existing launch controls, and the pilot reader if running. Keep a record of the current revision. From the pilot account, check that the remote is correct and the worktree is clean on the feature branch. Resolve any discrepancy before proceeding.

~~~powershell
$p = "$env:LOCALAPPDATA\KBForgeChatPilot"
$py = "$p\venv\Scripts\python.exe"
$run = "$p\app\tools\kbforge_pilot.py"
Set-Location "$p\app"
git status -sb
git remote get-url origin
$previous = git rev-parse HEAD
git fetch origin feature/local-knowledge-chat
git merge --ff-only FETCH_HEAD
git rev-parse HEAD
& $py -m unittest discover -s tests -p "test_chat*.py"
~~~

Check HEAD against the handoff. Start both pilot processes together with their existing separate credentials. Keep the generation model qwen3.5:9b, 8192 context and qwen3-embedding:0.6b. To measure workspace timings, set `KNOWLEDGE_DIAGNOSTICS=1` in the isolated knowledge service launch environment before startup. Omit it for routine use. Optional `KNOWLEDGE_NEUTRAL_TERMS` is a comma-separated list of individual common brand tokens, set only on the service. Prefer the automatic default first. Never list product codes or operation words.

To roll back, stop the pilot, verify a clean checkout, use `git switch --detach $previous` with the recorded revision and restart both pilot processes. The previous tested revision was `6b91e0aff4523f48d833a950ccea599e0685a205`. The additive retry table is ignored by that version. To return to development use `git switch feature/local-knowledge-chat`. Do not reset a production index or change service accounts.

## Acceptance commands

The first command is deterministic and needs no installed model. The next three exercise the original Lumen HTTP, technical and mixed-manual baselines with installed models. Keep the review workspace on the fictional Lumen copy for its HTTP test. The last command starts the new three-round technical assistance run against installed Ollama directly with a disposable synthetic index. Run workers one at a time.

~~~powershell
& $py $run start --suite support --deterministic --repeat 3
& $py "$p\app\tools\kbforge_chat_acceptance.py" --port 18775 --repeat 3
& $py "$p\app\tools\kbforge_technical_acceptance.py" --ollama --repeat 3
& $py $run start --ollama --repeat 3
& $py $run start --suite support --ollama --repeat 3 --detach
~~~

Expected counts are 33, 36, 33, 24 and 33 passes respectively. Check each suite separately. The new synthetic suite checks call completion, actual provider identity, source IDs, status, key facts, exclusions, conditional checks, selected sequences and inline attribution. Inspect omissions or unexpected extra advice by hand. A deterministic pass demonstrates filtering and formatting with constant vectors. Only the explicit Ollama runs measure local inference.

For Triple Tap, launch and copy the new run ID on one line.

~~~powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_pilot.py" start --suite support --ollama --repeat 3 --detach | Out-String); Set-Clipboard -Value $result -AsOSC52
~~~

Replace RUN_ID. Change `status` to `results` to retrieve the compact report.

~~~powershell
$p="$env:LOCALAPPDATA\KBForgeChatPilot"; $result=(& "$p\venv\Scripts\python.exe" "$p\app\tools\kbforge_pilot.py" status --id RUN_ID | Out-String); Set-Clipboard -Value $result -AsOSC52
~~~

~~~powershell
$id = "RUN_ID"
& $py $run status --id $id
& $py $run results --id $id --json
& $py $run results --id $id --case T05 --case Y2 --private
& $py $run results --id $id --compare "$p\runs\EARLIER_ID"
& $py $run resume --id $id --detach
~~~

Use resume only for an interrupted run on the same commit and settings. Completed cases persist even if SSH closes and the host terminates the worker. Use a fresh run when changing snapshots or model versions. See the [run guide](chat-pilot.md#inspect-or-resume) for storage, synchronization, exit codes and cleanup. Status and results are read-only. Private JSON escapes non-ASCII text for safe transport through legacy consoles and decodes losslessly. Keep sensitive answers, questions, configuration and evidence on authorized devices. Select one case or repeat `--case` to limit size.

## Private evaluation

Use a **separate offline copy** without live publication, import or backup destinations. A different pilot root must have a separate absolute collection path, SQLite database, run directory and loopback ports. Do not reuse the Lumen cache. Verify access settings, optional draft visibility, OCR configuration and service revision before testing. The runner sends English questions with empty histories to the pilot workspace. It reads a fresh form token in memory and cannot modify content. Searching can populate the pilot index. All local workspace users have review access, so use only a trusted account and machine.

For example, if that isolated review workspace listens on port 18785, set the following variables privately and run the probe.

~~~powershell
$brand = Read-Host 'Collection brand'
$model = Read-Host 'Display model'
$receiver = Read-Host 'Presentation device'
$laptop = Read-Host 'Laptop name'
$meeting = Read-Host 'Meeting application'
& $py $run start --suite support --workspace 18785 --brand $brand --model $model --receiver $receiver --laptop $laptop --meeting $meeting --root "$p\private-runs" --detach
~~~

Use the same `--root "$p\private-runs"` for status, resume and results. Reports and run configuration are private files. Review the exact prompt and referenced excerpts locally. Compare like cases, collection snapshots and warm states. The comparison uses prior outcomes, answer changes and latency deltas. Private quality always requires human review. REVIEW and ABSTAIN are distinct from ERROR and SKIPPED. Delete completed private run directories in accordance with local policy.

## Retrieval and grounding

1. The engine builds passages from the current authorized snapshot. The original wording remains the generation question. Request-local analysis recognizes common tasks, technical terms and explicit model codes. It can remove a frequent leading product family token for retrieval while retaining the original variant and preserving model-specific constraints.
2. Technical tasks use one batch of query embeddings. Neutral and expanded semantic and BM25 rankings contribute reciprocal ranks with a constant of 60 and weights 0.48, 0.32, 0.12 and 0.08 respectively. A changed original query contributes a smaller additional semantic vote. Equal semantic scores are ignored. A task match contributes a separate ranking signal. Each article contributes once per ranking stream. General queries retain the prior lexical and semantic ranking. No generator call is needed for expansion or reranking.
3. Up to 30 articles feed evidence selection. Applicable emergency stops are still checked independently. A matching procedure can supply the entire answer. Coherent numbered sequences preserve their prerequisites and conditional escalation. Restarted lists fall back to individual checks. Recognizable rectangular tables retain headers and row labels. Ambiguous cells are omitted. An author can improve coverage with descriptive subheadings, one task per numbered list and explicit product and method labels.
4. The local model proposes an outcome and paired key/text claims in one call. Section metadata is shared within the prompt. Only server-issued evidence keys are eligible. Invalid claims can be dropped separately. The server restores verified step order, renders supported alternatives, assigns citations and groups draft labels. Unsupported paraphrases fall back to source text. Legacy provider output and explicit extractive tests remain supported. No generated query becomes evidence.

These heuristics cannot establish unrestricted semantic entailment. Complex merged tables, implicit prerequisites spanning pages, unknown terminology and overlapping product names may need clarification or manual review. Report a failure when a technically true statement is applied to the wrong model, task or method.

## Performance and diagnostics

Per-request diagnostics separate preparation, retrieval (including embedding), generation and gateway snapshot times. Durations overlap. `context_chars` measures evidence text only. `prompt_eval_count` and `eval_count` come from Ollama when available. Inspect `article_ranks` as request-local ordinals. The support runner maps them back to fictional target ranks for independent Hit@5, average recall@5, MRR@5 and all-target candidate coverage. Zero means absent from the pool. Keep cold indexing separate from warmed repetitions. The direct runner excludes workspace and PDF costs.

SQLite vector dimensions are checked on every read. The engine reuses a successful norm check only for identical packed bytes verified by SHA-256 in the latest partition. It still reconciles the entire eligible snapshot and computes similarities only for the requested model scope. No document or vector is restored from the memo.

Persistent embedding refusals are tracked by scope, language, content, status and model identity. Three isolated rejections trigger a 60-second backoff, doubling to at most one hour. Changed inputs or models can retry immediately. Transient service failures do not create new refusal records. A deferred entry still counts as missing and remains available lexically. Inspect `deferred_vectors`, `refused_chars`, `vectors_unresolved`, `passage_calls`, `batch_failures` and `fallback`. A model refusing one input no longer forces an embedding call on every question during backoff.

Review snapshots pipeline up to four PDF hashes while preserving document order. Both passes enumerate eligibility and read file contents. Conversion failures can be reused for the current minute, keyed by input digest, path, scope and OCR language. A changed digest invalidates the result. Coverage warnings remain visible. Do not infer that an incomplete page proves the absence of a feature.

## Checking incomplete procedure recovery

Use the isolated pilot variables above. Run the mixed-manual pair first, then run the entire mixed suite. Both use fictional documentation and the installed local models. Substitute the printed run ID for RUN_ID.

~~~powershell
& $py $run start --suite mixed --ollama --case T02 --case M02 --repeat 3
& $py $run results --id RUN_ID --json
& $py $run start --suite mixed --ollama --repeat 3
~~~

Expect six passes for the pair and 24 for the complete suite. For both wireless answers, verify installation, opening the display sharing screen and entering the displayed pairing code in that order. The original evaluator checks each step. Use `results --id RUN_ID --case T02 --private` to inspect the answer and citations locally.

The compact JSON metrics distinguish unique model selections (`validated_keys`) from omitted procedure statements restored by the application (`restored_steps`). The subset after the last selected key appears in `restored_trailing_steps`. Counts include attached prerequisites and conditional escalation. In synthesis, `verified_claims` counts accepted wording and `documentary_claims` counts source wording used for omissions or rejected rewrites. Their sum is `rendered_claims`. See `rejected.unverified_rewrite` for failed wording checks. The `incomplete_procedure` and `ambiguous_procedure` rejection counts refer to candidate lists, including distractors. A restart separates lists. A missing number within a list or multiple plausible lists under a shared heading can prevent recovery. No recovery is attempted from an unknown outcome or fabricated key alone.
