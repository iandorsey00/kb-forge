# Step 101H · isolated Windows validation after 101G

Keep confidential evaluation on hold. First run the unchanged 39 fictional cases against the corrected reader, then repeat the existing controls. A mechanical pass does not establish technician usefulness. The operator's earlier real Windows experiment measured 17/39 with A and 38/39 with B. Those observations predate this revision. There has been no change of model or automatic selection policy.

## Stage the isolated checkout

Use the existing private pilot account, local Pandoc, Python 3.13 environment, Git, PowerShell 7 and local Ollama with cloud features disabled. Leave installed production components and existing vector and summary databases alone. The direct reader requires neither a running workspace nor credentials. Keep all runs on private local storage outside the checkout, collection, backups and export paths. They are unencrypted.

Start in a new pilot parent directory. Verify the handoff ZIP with `Get-FileHash -Algorithm SHA256` against the separately supplied digest before extracting it. Set `$h` to the extracted folder. Compare the SHA from the delivery message, controller manifest, official Git remote and local checkout. Each line is a separate command. Stop on a mismatch or nonzero setup exit. Use a fresh destination with no checkout filters or local files. The optional handoff verifier checks raw file bytes with CRLF conversion disabled.

~~~powershell
$h = "$env:LOCALAPPDATA\KBForgeChatPilot\Step101G"
$m = Get-Content -LiteralPath "$h\controller.json" -Raw -Encoding utf8 | ConvertFrom-Json
if ($m.commit -ne 'DELIVERED_SHA') { throw 'Wrong manifest' }
git clone --config core.autocrlf=false --single-branch --branch feature/local-knowledge-chat https://github.com/iandorsey00/kb-forge.git kbforge-101g
Set-Location kbforge-101g
if ((git rev-parse HEAD) -ne $m.commit -or (git status --porcelain)) { throw 'Unexpected checkout' }
git switch --detach $m.commit
git fsck --full
~~~

In that checkout, adapt the two path variables to the existing pilot if needed. Reapply the same process settings on reconnect. Use a new unique run root for each campaign and retain its path.

~~~powershell
$p = "$env:LOCALAPPDATA\KBForgeChatPilot"; $py = "$p\venv\Scripts\python.exe"; $r = "$p\reader-101h-runs"
$env:PATH = "$p\pandoc;$env:PATH"; $env:PYTHONUTF8 = '1'; $env:PYTHONIOENCODING = 'utf-8'; [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); $OutputEncoding = [Console]::OutputEncoding
& $py -V; (Get-Command pandoc -ErrorAction Stop).Source; pandoc --version
& $py -B "$h\verify_checkout.py"
& $py -B -c "import hashlib,subprocess; print(hashlib.sha256(subprocess.check_output(['git','ls-tree','-rz','--full-tree','HEAD'])).hexdigest())"
$env:OLLAMA_LOCAL_PORT = '11434'; $env:KNOWLEDGE_MODEL = 'qwen3.5:9b'; $env:KNOWLEDGE_EMBED = 'qwen3-embedding:0.6b'; $env:KNOWLEDGE_CONTEXT = '8192'
(Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags').models | Select-Object name,digest
~~~

Verify the actual Pandoc directory, Python version, tree digest and installed local model tags before launch. The direct client defaults to the four settings above and `KNOWLEDGE_TIMEOUT=120` seconds per HTTP operation. Embeddings remain 1024 dimensions. The reader uses temperature 0, thinking off, context 8192, output reserve 768, and schema 1. No models are downloaded. The direct assisted runner checks the installed tag digest before and after each writer request. Those local metadata checks and the installed-model guard are included in generation timing. One generation call means one chat request. Source mode makes no provider requests.

For the optional isolated workspace use the [existing review setup](chat-reader.md#isolated-windows-controller-contract). `KBFORGE_CHAT_READER` and `KNOWLEDGE_READER` default off and require `1` in the workspace and service respectively. Keep `KBFORGE_CHAT_COLLECTION` bound to the exact authorized directory, `KBFORGE_CHAT_DRAFTS` off unless independently authorized, and `KNOWLEDGE_REVIEW_KEY` distinct from other keys. The workspace port in these examples is 18775. The service port `KNOWLEDGE_PORT` defaults to 8777 and must agree in both processes. `KNOWLEDGE_PIPELINE` defaults to legacy. `KBFORGE_EVALUATION_KEY` is unnecessary for direct tests. It remains mandatory for private HTTP evaluation. See [settings](chat.md#operator-settings) for the unchanged service and cache options.

## Launch one worker at a time

The launcher prints `id`, `attempt`, `acknowledged` and initial `stage`. Save the ID immediately. It waits up to 15 seconds for acknowledgement, which only proves startup. Check status if acknowledgement is missing. Do not launch a second copy to check progress. Substitute actual IDs below. Reconnect in the same checkout with the same root and interpreter. Confirm SSH logoff survival on this host.

**A · Source.** Require all 117 PASS and zero inference or cache reconciliation. Inspect the final status and saved report before beginning B.

~~~powershell
& $py -B tools/kbforge_pilot.py start --suite reader --ollama --view source --repeat 3 --detach --json --root $r
~~~

**B · Assistance.** This single launch opts into continuation and local capture of parsed fictional claims for subsequent investigation. Omit `--capture-proposals` to leave capture off. Do not run both variants unless planning separate trials.

~~~powershell
& $py -B tools/kbforge_pilot.py start --suite reader --ollama --view assist --repeat 3 --continue-on-case-error --capture-proposals --detach --json --root $r
~~~

**Progress and results.** `--watch` prints every five seconds until terminal. Heartbeat age and idle since real progress are separate. The time format is HH:MM:SS with unknown ETA until sufficient work completes. Only cancel or resume the intended run. A late provider response can still finish after cancellation and is discarded.

~~~powershell
& $py -B tools/kbforge_pilot.py status --id RUN_ID --root $r --watch
& $py -B tools/kbforge_pilot.py status --id RUN_ID --root $r
& $py -B tools/kbforge_pilot.py status --id RUN_ID --root $r --json
& $py -B tools/kbforge_pilot.py results --id RUN_ID --root $r --json
& $py -B tools/kbforge_pilot.py results --id ASSIST_ID --compare "$r\SOURCE_ID" --root $r --json
& $py -B tools/kbforge_pilot.py cancel --id RUN_ID --root $r
& $py -B tools/kbforge_pilot.py resume --id RUN_ID --root $r --detach --json
~~~

Check that every compared row is `matched=true`. Only comparison against saved run folders checks trial digests. A digest combines the request selection, language, heading, edition, question, prior questions and authorized snapshot. Keep generation and source rendering measurements separate. Neither one measures decision time.

### Safe UTF-8 and OSC52

Prefer a direct file read. Windows native-process decoding can corrupt correct UTF-8 bytes before the clipboard sees them. `results --utf8-report` atomically writes a fixed filename in that run's directory and prints a short ASCII JSON acknowledgement. Use the exact filename from the acknowledgement. A nonzero result code can accompany a valid failure report. These lines refuse stale or unexpected names. The first displays and copies a compact sanitized summary. The second loads metrics without clipboard transfer. OSC52 requires PowerShell support for `Set-Clipboard -AsOSC52` and an enabled ShellFish terminal.

~~~powershell
$id='RUN_ID'; $a=(& $py -B tools/kbforge_pilot.py results --id $id --root $r --utf8-report | ConvertFrom-Json); if ($a.id -ne $id -or $a.saved -ne 'summary.txt') { throw 'Export failed' }; $s=Get-Content -LiteralPath "$r\$id\summary.txt" -Encoding utf8 -Raw; Write-Host $s; Set-Clipboard -AsOSC52 -Value $s
$id='RUN_ID'; $a=(& $py -B tools/kbforge_pilot.py results --id $id --root $r --json --utf8-report | ConvertFrom-Json); if ($a.id -ne $id -or $a.saved -ne 'summary.json') { throw 'Export failed' }; $rows=(Get-Content -LiteralPath "$r\$id\summary.json" -Encoding utf8 -Raw | ConvertFrom-Json).results
~~~

For **authorized local inspection only**, choose a case. The first command prints JSON with escaped text. The second writes `private.json` and reads it exactly once. The third shows answer and parsed proposal locally while escaping terminal controls. Omit `--case` for every case. A later private export replaces this report, leaving original checkpoints untouched. Never put private output on OSC52. Treat parsed strings and HTML as untrusted data.

~~~powershell
& $py -B tools/kbforge_pilot.py results --id RUN_ID --case R32 --root $r --private
$id='RUN_ID'; $a=(& $py -B tools/kbforge_pilot.py results --id $id --case R32 --root $r --private --utf8-report | ConvertFrom-Json); if ($a.id -ne $id -or $a.saved -ne 'private.json') { throw 'Export failed' }; $detail=Get-Content -LiteralPath "$r\$id\private.json" -Raw -Encoding utf8 | ConvertFrom-Json
$detail.results | ForEach-Object { Write-Host ($_.result.answer -replace '[\p{Cc}\p{Cf}-[\n]]','�'); Write-Host (($_.result.trace.proposal | ConvertTo-Json -Depth 6) -replace '[\p{Cc}\p{Cf}-[\n]]','�') }
~~~

Check `干燥布料 · ±0.4 mg 20 °C 2–5 → [1]` and repeated indented steps visually. Preserve line breaks and indentation. Avoid recoding the already decoded string. PowerShell execution, SSH interruption and clipboard behavior need verification on the actual host.

## Terminal and storage contract

- `ready` precedes worker acknowledgement. `preparing`, `connecting`, `running engine` and `waiting for workspace` are active. A status read alone returns 0 on successful inspection. Controllers must inspect `stage`, `exit_code` and `evaluation_complete`. A detached launch is not the worker result.
- `complete` with 0 means all mechanical checks passed. Code 3 means human review or abstention. `failed` with 1 means one or more failed expectations. Code 2 covers errors, cancellation or incomplete execution. `canceled` and `interrupted` are separate states. `--watch` returns the terminal code. Results return the code for the selected rows. Inspect the whole run before promotion.
- By default the first ERROR stops the reader. `--continue-on-case-error` permits only direct, completed, single-call fictional responses with a rejected JSON/schema/claim contract. This includes empty text, contradictory outcomes and invalid references. Each error remains ERROR. No automatic inference retries occur. `failed` with `evaluation_complete=true` means the loop finished with unsuccessful rows. A crash or early stop leaves evaluation incomplete. `completed` excludes ERROR, CANCELED and SKIPPED. `attempted` and `counts` show the difference. A per-case timeout defaults to 600 seconds, adjustable to 1–3600 using `--timeout`. A shorter transport deadline wins.
- Stop on the first infrastructure, tag identity, authorization, edition, cancellation, changed snapshot, cache/call integrity, timeout, interrupted or truncated response failure. Continuation cannot be selected for workspace runs. `--capture-proposals` is accepted only on direct fictional assisted starts. There is no new private model capture path.
- Keep the same run root, commit, interpreter, model settings and collection. The worker locks the root, verifies `config.sha256` and checksums the installed tag identity in `writer.json` on a real assisted run. Atomic per-case and state checkpoints are preserved in `attempt-*` folders. Resume only retries missing, canceled or error rows. Keep the original failure record even if retry succeeds. Earlier reports remain readable with absent new fields. Never resume across revisions. Delete only completed private trial folders after authorized retention. No changes to embedding or summary storage.

## Diagnostics and interpretation

The version 1 protocol now reports `reader_version=2`, `prompt_version=edition-2` and `schema_version=1`. The exact tested addition to the original system message is independently recorded as `CONTRACT` in [the packet test](../tests/test_chat_reader_packet.py). The outcome-first schema, field order and claim limit of 12 are unchanged.

| Saved fields | Interpretation |
| --- | --- |
| `generation_model`, `context`, `output_budget`, `packet_bytes`, `request_bytes`, `prompt_eval_count`, `eval_count` | Planned serialized UTF-8 packet and actual writer request size, zero request bytes without generation. Real token counts appear only when supplied. The context estimate reserves 512 for wrapping and 768 for output. |
| `generation_calls`, `generation_attempted`, `generation_completed`, `response_completed`, `completion_reason`, `response_issue` | A complete transport can contain unusable JSON. Check for `malformed_json`, `empty_text`, `invalid_structure`, `malformed_claim`, `empty_claims`, `invalid_reference`, `outcome_claim_conflict`, `truncated`, `incomplete_response`, `model_mismatch` and `provider_failure`. |
| `returned_outcome`, `proposed`, `populated_claims`, `outcome_claim_conflict`, `invalid_structure`, `invalid_reference`, `unsupported_rewrite`, `rejected`, `rejection_reasons` | Populated counts nonempty claim text. A procedure reference may use empty text. An empty limitation is legitimate. Populated limitations are never promoted. |
| `available`, `omitted`, `evidence_keys`, `selected_evidence`, `selections`, `exact`, `accepted` | Authorized spans, scoped omissions, available references, distinct selected keys, empty procedure references, exact selections and supported rewrites. |
| `relevance`, `relevance_reason`, `fallback` | A selected key can still be withheld for insufficient subject or attribute support, missing applicability, incompatible or ambiguous scope, conflicting evidence, incomplete or ambiguous dependencies, context or trust limits. `documentary_recovery` marks restored evidence. |
| `recovered`, `restored_steps`, `documentary_claims`, `verified_claims`, `rendered_claims`, `citations` | Restoration and final display are counted separately. A zero-call procedure is application-only. Only displayed generated claims count as verified rewrites. |
| `classification`, `reasons`, `status`, `semantic` | Distinguish user-visible outcome from scoring and human assessment. `REVIEW` remains the semantic default. The default report omits question, answer, source text and proposals. |
| `temperature`, `ms`, `latency_ms` | First request by language per attempt versus repeats. See original rendering, extraction, preparation, generation, validation and revalidation separately. Aggregates include count, mean, median, nearest-rank P95 and maximum. Writer, no-writer and recovery series overlap display categories. Avoid summing them. |

`result.trace.proposal` exists only for eligible opted-in parsed responses. It records recognized outcome and key/text pairs with sensitive markers filtered. Provider envelopes, hidden reasoning, extra attributes and malformed JSON are not captured. Compare against `trace.spans`, `selected_keys`, `verified_keys` and `restored_keys`. Counters and classifications remain available separately. The original article and scope are checked before release. Some situations with poorly marked variant boundaries or ambiguous dependencies still require a technician to inspect the source. Cold PDF extraction remains process-local.

### Gates and further controls

Require 117/117 assisted technical passes, zero outcome contradictions, invalid references and invalid generations, expected withholding and independent safety behavior. Verify zero embedding, selection, expansion, summary and reconciliation counters. Reject more than one writer call per request. Inspect R06 and R32 together. Verify R10 conditions, R03 and R25 order, R11 attribution and R18 qualification. Look at repeated writer distributions separately from withheld and safety cases. Review technical usefulness independently.

Run these established controls sequentially, checking terminal status after each. Use the Lumen HTTP command only against the approved disposable Lumen workspace. Technical scale and the durable fictional controls operate directly.

~~~powershell
& $py -B tools/kbforge_pilot.py start --suite article --ollama --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite article --ollama --style natural --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite article --ollama --expand --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite mixed --ollama --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite support --ollama --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite mixed --ollama --case T02 --case M02 --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_pilot.py start --suite article --ollama --case T02 --case M02 --repeat 3 --detach --json --root $r
& $py -B tools/kbforge_technical_acceptance.py --ollama --repeat 3
& $py -B tools/kbforge_chat_acceptance.py --port 18775 --repeat 3
~~~

For deterministic regression replay, run `& $py -B tests/reader_replay.py "$r\replay.json"` with a new output name and existing external parent. To compare with the baseline, run the same script by absolute path from the root of a separate clean 7289eea checkout, using another output name. It replays only the supplied fictional proposals and labeled controls. Deliberate failures are expected. Run `& $py -B -m unittest discover -s tests -p "test_chat_reader*.py" -v` for assertions. This is independent of Ollama.

Keep the private longitudinal probes, unseen tasks and [technician comparison](chat-reader-pilot.md#counterbalanced-independent-evaluation) on hold until all fictional gates pass and the operator authorizes a separate evaluation.

## Disable or roll back

Close review tabs. Stop only isolated pilot processes and return both switches to off in the respective launch environments. Restart the original pilot commands. For a full Step 101G rollback, first verify an unmodified isolated checkout, then switch that checkout to the previous tested commit. No branch rewrite, service change, cache deletion, model change or reimport is involved.

~~~powershell
$env:KBFORGE_CHAT_READER='0'
$env:KNOWLEDGE_READER='0'
if (git status --porcelain) { throw 'Preserve local changes before rollback' }
git switch --detach 7289eea6eaa0cbd43f54dd87ca54b3950c2e258d
git rev-parse HEAD
~~~
