# Step 104 Windows search validation

Use PowerShell 7 and a clean, pinned pilot clone with the repository dependencies, Pandoc and the existing PDF/OCR tools. Run these commands from that clone. Use a separate private, local run directory and a read-only snapshot copy. Saved per-case results contain IDs and excerpts. Keep them private. The default console report contains aggregate checks and call counts only.

For interactive activation and rollback, see [Intelligent Search](intelligent-search.md). The pilot CLI runs independently of the workspace listener. A semantic trial requires access to the installed local Ollama embedding model.

## One-line controls

~~~powershell
$r = "$env:LOCALAPPDATA\KBForgeSearchPilot\runs"
python -B tools/kbforge_pilot.py search start --root $r --mode compare --repeat 2 --distractors 200 --detach --json
python -B tools/kbforge_pilot.py search status --root $r --id RUN_ID --watch
python -B tools/kbforge_pilot.py search status --root $r --id RUN_ID --json
python -B tools/kbforge_pilot.py search results --root $r --id RUN_ID
python -B tools/kbforge_pilot.py search cancel --root $r --id RUN_ID
python -B tools/kbforge_pilot.py search resume --root $r --id RUN_ID --detach --json
~~~

Save the unique run ID. Acknowledgement means the worker started. After an SSH disconnect, recreate the directory variable and run status with the ID. Windows host policies can terminate a detached child when SSH disconnects. Resume an interrupted or canceled run with the same code, configuration, model and collection. Atomic per-case files preserve finished checkpoints. Status reports the case, completed count, elapsed time and time since meaningful progress in HH:MM:SS. A heartbeat updates about every five seconds during blocking work. Cancellation discards a late response and preserves compatible checkpoints. The underlying request may take additional time to exit.

The fictional comparison arms use the workspace catalog, existing knowledge search, revised hybrid, and revised hybrid with the semantic provider unavailable. The comparison uses a deterministic token-based provider. Use **--cold** to rebuild the search index and memory embeddings per repetition. A cold or warm label describes application state and does not infer GPU residency.

## Authorized private files

Keep private inputs and snapshot copies outside Git, web roots, shared folders and the run directory. See the [fictional benchmark template](search-benchmark-example.json). Existing reader JSON and JSONL files with question, language and article or accepted fields can be reused. Add a heading, excerpt, position or physical page for optional location grading. Grading fields stay in the evaluator. The retrieval request carries the query and language only.

~~~powershell
$c = 'C:\Pilot\authorized-snapshot'; $b = 'C:\Pilot\private\questions.jsonl'; $v = 'C:\Pilot\private\compatible-vectors.sqlite'
python -B tools/kbforge_pilot.py search start --root $r --collection $c --benchmark $b --mode lexical --repeat 2 --detach --json
python -B tools/kbforge_pilot.py search start --root $r --collection $c --benchmark $b --mode semantic --ollama --legacy-cache $v --repeat 2 --detach --json
~~~

Omit **--legacy-cache** for a cold cache comparison. The legacy SQLite copy is read-only. Use **--ocr eng+chi_sim** when the isolated snapshot includes scans and the relevant local language packs are installed. Use **--drafts** only for an authorized review. **--timeout** caps an individual search or preparation operation. Each private case rechecks snapshot identity before saving a result. This can dominate timing with large PDF originals and is measured separately.

A **FAIL** signals a mechanical expectation failed, such as a target missing from the top five or evidence returned outside the permitted scope. A **REVIEW** requires human judgment, including private cases that pass mechanical checks. A **complete** stage means the runner reached the end. Check grading outcomes separately. Individual case files are in the run’s checks directory. Keep those files out of support packages and public reports.

## Explicit ShellFish clipboard command

Run this one-liner only when you intend to copy a sanitized aggregate to your iPhone. ShellFish and PowerShell must support OSC52. Read private case files locally and keep excerpts and diagnostics off the clipboard.

~~~powershell
$s = (python -B tools/kbforge_pilot.py search results --root $r --id RUN_ID | Out-String -Width 220); Write-Host $s; Set-Clipboard -AsOSC52 -Value $s
~~~

## Technician validation

Use unseen support tasks in English, Simplified Chinese and mixed technical terminology. Record time from receiving the question to opening the verified original passage, then time to a correct decision. Record inaccurate or abandoned tasks separately. An independent reviewer should verify the edition, highlighted block or physical page. Keep reference labels independent of search requests. Include cold and warm runs, plus changed-document or PDF replacements on an isolated copy. Record early keyword visibility, semantic completion, extraction coverage, navigation and restored position separately. Keep the prior private questions separate from any tuning fixtures.
