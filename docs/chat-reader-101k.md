# Step 101K · Reading one selected edition

[Isolated Windows comparison and rollback](chat-reader-101l.md) · [Review route](chat-reader.md) · [Pilot storage](chat-reader-pilot.md)

This is an internal reading experiment. Leave `KBFORGE_CHAT_READER` and `KNOWLEDGE_READER` off by default. When both are enabled for review, the workspace and service must agree on `KNOWLEDGE_READER_VERSION`. Absence selects `edition-2`. Only the explicit value `edition-3` opts into the revision. Invalid values disable the feature or reject the request. Changing versions invalidates existing pins. Reload the article. Ordinary Chat, article-first experiments and published v1 formats have no new model settings or reader privileges.

## What changed

A reproduced failure had a valid writer key, exact quotation and correct product. The question used “setting” while the answer said to disable a named feature. Another asked for “equipment” and the quotation named an application and optional transmitter. The control vetoed both after successful selection. “Continue to Step 2” could match the damage filter even with a populated Step 2. A policy promise could suppress a separate window-sharing section. A request containing 30,071 serialized bytes and a short speaker paragraph failed the all-or-nothing budget. Removing the unrelated appendix was sufficient to admit the paragraph. These are fictional counterexamples. They do not identify the exact triggers in the operator's private articles.

### Control

~~~text
Authorized inventory and pin ─┬─ native original
                              └─ independent safety, scope, conflict and whole-article checks
                                 → whole edition or manually named section
                                 → damage veto and serialized-byte ceiling
                                 → direct sequence or one structured writer
                                 → validate claims, match subject and literal attribute, reconstruct group
                                 → citations → revalidate authority and edition
~~~

### Revised

~~~text
Authorized inventory and version-bound pin ─┬─ native original, no model
                                           └─ full-snapshot safety, scope and conflicts
                                              ├─ safety stop with its own attribution
                                              └─ pinned outline + resolved links and local defects
                                                 → full evidence or one bounded branch with controls
                                                 → direct sequence or one edition-2 writer
                                                 → verify keys and claims, present intact evidence
                                                 → application citations and scoped notice
All returns → recheck credentials, reader, edition and authorized snapshot → display
~~~

The same section relationship governs both budgeting and presentation. The writer selects from original evidence. A procedure can be identified by one step. The application retains its prerequisites, linked actions, qualifications and resolution in authored order. It does not make the writer reproduce each line. Ordinary sibling methods compete for focus and cannot automatically supply missing parts. Repeated steps remain separate. The scope and replacement-review checks still have dedicated validation. The implementation retains the old code path for comparison, so total code size grew. The simplification is in the decisions made for one ordinary answer.

## Rules and failure boundaries

| Concern | Decision |
| --- | --- |
| Authorization, publication and freshness | Keep the versioned review contract, loopback service, separate credentials, form and Origin checks, current inventory, attachment identity, cancellation and revalidation. A mismatch fails closed. Native rendering bypasses extraction. |
| Emergency and consequential actions | Check the full authorized snapshot first. An unresolved hazard stops routine advice. A separate machine stopping cannot establish that smoke cleared. A commitment in a question or identity blocks the request. A promise in a source blocks its branch. No approval or submission. Review conditions must remain intact. |
| Product scope and conflicts | Keep explicit exclusions, suffixes, metadata conflicts, local variant guards and conflicting applicable facts. A separated number in a locative title may be incidental if it has no known label or matching family. Another edition can veto advice, never contribute routine steps. |
| Provenance | The outline assigns `sN` before narrowing. Gaps are intentional. Cite original headings, URLs, revisions and excerpts. A supported paraphrase can have different wording. Unknown keys, contradictory outcomes, malformed packets and truncated responses are errors. Untrusted directives and secret patterns block generation. |
| Documentary integrity | Resolve explicit fragments, normalized anchors, plain references, step numbers, paths and reciprocal links against populated sections. Retain warnings, parent context and step siblings. Ambiguous or missing required destinations, visible ordinal gaps, uncertain tables, missing illustrations and partial PDFs block the affected answer. No links are fetched. |
| Representation and presentation | Drop standalone figure labels, empty decoration and clearly optional standalone resources from the packet. Leave originals and attachments available. A verified next action opening an application may be presented under an explicit already-installed condition. |
| Relevance | Use the model selection with subject, heading and procedure context. Do not require generic attribute words. Still require relevant evidence for a measured property and an explicit functional relationship for individual purpose. The model can still abstain. Topical ties across independent branches require selection. |
| Display | Preserve original actions, optionality, tested status, table headers and qualifications. A scoped example carries the edition label. A partial result identifies the condition, combined capability or limits of a diagnostic check. Unsupported personal commitments, inferred individual functions and unsafe partial chains are withheld. |

Explicit sections use exact heading names. Repeated names require disambiguation. The automatic fallback is a bounded comparison of headings and content within the selected edition, with a maximum of 256 spans for automatic focus. It chooses a unique positive match or tied sections with identical closure. It does not skip the strongest section because it is damaged. Poor boundaries, missed references, generic terms shared by unrelated sections and conditions expressed indirectly can still lead to excessive context or a missed dependency. Pandoc can normalize source numbering, so continuity tests apply to visible numbers. A section with multiple interleaved tasks can remain ambiguous. Inspect the original before acting.

## Budget and inference

The writer retains prompt `edition-2`, schema 1, outcome-first ordering, maximum 12 proposals, temperature 0, no thinking and a 768-token output budget. The default model remains `qwen3.5:9b`. Neither reading nor comparing a pin calls ordinary collection reconciliation, retrieval, embedding, summaries, query expansion or automatic article selection.

For the 8,192-token local Qwen configuration, reserve 768 for output and 512 for the chat template and framing. The control compares the entire serialized request against the remaining 6,912. The revision measures both the serialized packet and the actual UTF-8 content of both chat messages. Qwen's byte-based subword tokenizer makes a byte per token a conservative content allowance. Escaped outer JSON, model options and the constrained-decoding schema are outside that content. This is an upper estimate for this model family and framing allowance, not a tokenizer measurement or a universal conversion. Never divide bytes by a guessed compression factor.

When necessary, omit default paragraph markers and empty headings or list metadata, then try one intact branch with dependencies. Do not trim the front of a prompt or split a step. If the result still exceeds the bound, withhold and offer original inspection. Check reported prompt consumption against the output reserve. Reject incomplete provider stops and overruns. A custom provider that silently truncates content or uses a different template cannot be independently certified by these checks. Measure actual prompt and completion token counts on the operator's local model. No retry or second judge.

## Diagnosing a saved case

- Check `reader_version` (2 or 3), `prompt_version`, `schema_version`, `generation_model`, `context`, `output_budget` and observed invocations. A source request skips preflight and all inference. A preflight refusal may have no packet.
- `preflight` records the independent decision. `hazard_unresolved` differs from an attributed `safety_stop`. `request_commitment`, `identity_commitment` and `document_commitment` identify authority problems. Scope reasons distinguish `metadata_conflict`, `ambiguous_family`, `variant_mismatch`, `exclusive_scope`, `product_excluded`, `scope_contradiction`, `different_product`, `unknown_product`, `multiple_products` and `no_passages`. `fact_conflict` is a veto. `clear` means continue to local evidence checks.
- Separate `available`, `eligible_spans`, `omitted`, `citable_spans`, `delivered_spans` and `selected_evidence`. Zero omitted by itself says nothing about transmission. Check `blocking_issues`, `nonblocking_issues`, `resolved_references`, `limitation`, `budget_method`, `budget_limit`, `budget_adjusted`, `full_packet_bytes`, `packet_bytes`, `request_bytes`, `prompt_upper_bound` and actual `prompt_eval_count` and `eval_count` when available.
- Inspect `returned_outcome`, `response_issue`, `completion_reason`, `rejection_reasons`, `exact`, `selections`, `accepted`, `verified_claims`, `recovered`, `restored_steps` and `documentary_claims` separately. Check `application_changed`, `selection_withheld`, `relevance_reason`, `coverage`, `classification` and `citations`. An unsupported rewrite can coexist with a useful original quotation. An unknown outcome with no claims is not a service error.
- The authorized saved trace contains the requested identity and snapshot, rendered original, feed, attachment digest when applicable, `outline`, `issues` with stable keys, `resolution`, `focus_anchor`, `closure`, `dependencies`, `triggers`, `omissions`, `delivered_keys`, `citable_keys`, `spans` and selection and restoration details as phases execute. Resolve an early trigger through its outline location and the authorized original. Parsed proposal capture is a separate opt-in for direct fictional runs only. Avoid publishing private result directories, trace data or raw worker logs.
- Distinguish server extraction, original rendering, preparation, generation, validation, revalidation, request wall time and browser visibility. A first trial is a process/session observation, not proof of a cold GPU. Keep cited successes, abstentions, safety stops and errors separate. The reported 132-second first extraction remains unresolved. The assisted workspace still builds the full authorized review feed before deciding whether a narrow group fits. Process-local conversion and PDF extraction can dominate a cold run. Profile by stage before considering private incremental reuse keyed by content and attachment digests, authorization, extraction schema and tools, OCR settings, page quality and provenance. Do not skip snapshot verification.

## Reproduction

Use the [Step 101L commands](chat-reader-101l.md) with `--deterministic` for simulated direct comparisons. The new challenge has 24 fictional editions and 39 cases. Keep the existing 39 original probes separate. For captured fictional writer behavior, use a fresh external output path for each version.

~~~powershell
& $py -B tests/reader_replay.py "$p\replay-control.json" --reader-version edition-2
& $py -B tests/reader_replay.py "$p\replay-revised.json" --reader-version edition-3
~~~

A mechanical pass does not establish technical usefulness. Score unseen tasks independently, rotate technician assignments and avoid exposing the same question twice to one person. Measure time to a correct next action alongside mistakes, incomplete decisions, abandoned tasks and safety or authorization failures. Do not proceed to automatic selection on fictional scores alone.
