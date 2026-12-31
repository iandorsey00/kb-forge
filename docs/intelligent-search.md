# Intelligent Search

Intelligent Search is an opt-in, loopback workspace feature for finding authorized editions and reading their original documents. It returns edition metadata, source passages and original locations. Search makes zero generation, AI article-selection, AI query-expansion or summary calls.

Use **Intelligent Search** in workspace navigation. Enter an article number, model, phrase, symptom or question. Use the language, status, product and category filters to narrow results. Each page has up to ten editions and each edition has up to eight matching locations. **简体中文** changes the search interface language independently of the result language filter.

- **PulseLatch** returns two identical instructions in the fictional latch manual. **List item 7** opens the second occurrence, preserving the restarted numbering, bold formatting, nested qualification and surrounding table.
- **如何调整 sensor bias？** finds the Simplified Chinese packaging-line procedure. **RV-21S** finds the model’s metadata and the separate latch-manual exclusion. Check the original wording for the model, revision and procedure that apply.
- **Copper test** finds the original table row containing **8 ms** and **Only when wet**. Simple column headings are displayed separately. Inspect the original table for complex headers, spans and uncertain associations.
- A PDF result links to the verified physical page and labels OCR as approximate. Viewers that ignore the page fragment still show the complete original. Use the displayed page number to navigate. Reliable text coordinates are unavailable for exact PDF highlighting.

**Previous** and **Next** move among returned locations in the same article. Use **Alt+↑** and **Alt+↓** from the reader controls. **Clear highlight** removes the decoration. **Back to results** and browser Back restore the existing results and scroll position in memory. **Full article** opens the regular workspace article and its document actions. The search reader uses the original article’s paper palette inside the configured workspace theme. Print uses the complete rendered article and hides the search controls and decoration.

## Activation and rollback

Use the full pilot checkout, an isolated workspace and a collection copy. The review key is a high-entropy, process-scoped local credential. Generate a fresh key in an isolated trial. Keep credential values out of source files, clipboard and command arguments.

~~~powershell
$c = (Resolve-Path 'C:\Pilot\fictional-collection').Path
$env:KBFORGE_INTELLIGENT_SEARCH = '1'
$env:KBFORGE_SEARCH_COLLECTION = $c
$env:KNOWLEDGE_REVIEW_KEY = python -c 'import secrets; print(secrets.token_hex(32))'
python -m kbforge "$c" --port 18775
~~~

The default is published editions and keyword retrieval. Set **KBFORGE_SEARCH_SEMANTIC=1** before starting the isolated workspace to use the installed loopback Ollama embedding provider. Existing OLLAMA_LOCAL_PORT and KNOWLEDGE_EMBED settings apply. The default embedding is qwen3-embedding:0.6b. Optionally set KNOWLEDGE_CACHE to the absolute path of a compatible, authorized cache copy. Set **KBFORGE_CHAT_DRAFTS=1** for a scope authorized to inspect drafts. Unapproved drafts are labeled explicitly. KBFORGE_CHAT_OCR applies the existing local OCR configuration.

To roll back, close the isolated workspace, remove KBFORGE_INTELLIGENT_SEARCH, KBFORGE_SEARCH_COLLECTION and KBFORGE_SEARCH_SEMANTIC from its launcher, and reopen it normally. Search creates no collection migration or persistent extraction store. It opens legacy vector caches read-only. The regular catalog, Chat and static publication formats keep their existing controls.

## Architecture and ranking

- The workspace adapter binds a collection path and review credential to a loopback workspace. Search POSTs require the workspace form token, numeric same-origin origin and purpose header. The credential stays on the workspace process.
- The first inventory supplies authorized titles, article IDs and product metadata immediately. Bounded Markdown and PDF queues prepare richer passages independently. Markdown ordinals come from the same rendering path used for the original. Existing PDF extraction provides physical page provenance. Search refreshes advance the queues. Filtering and request cancellation leave already-submitted extraction work running.
- The core in **local_knowledge/search.py** accepts structured requests and authorized edition projections. NFKC, case folding, dash folding, punctuation-preserving identifier tokens and CJK bigrams support bilingual retrieval. Exact IDs, titles, model metadata, alias text, quoted phrases and heading/body evidence contribute to ranking. The existing BM25 routine supplies lexical scores. Optional section vectors join through edition-local anchors. Weighted reciprocal ranks blend the signals with one best score per edition per stream. Publication status remains a filter and display field.
- The product label distinguishes a listed model, explicit exclusion, matching alias, incidental mention and unknown scope. Tested configurations and variant restrictions remain in the original wording. Exclusion detection covers common bilingual forms and can miss unusual qualifications. Search leaves technical decisions to the operator and uses no answer eligibility or procedure assembly filters.
- Literal results use text from an actual rendered block. Oversized excerpts lead to the full original to avoid cutting qualifiers. Some long PDF text and image-heavy material remains inspectable only on the original page. Related-content results identify a section or verified page and supply no synthetic literal match.
- The workspace capability binds the collection, form session, authorization configuration, ID, language, edition contents and block proof. The resolver checks the currently authorized edition before and after rendering. A match to an outdated edition requires a fresh search. A mismatched block can position at a verified containing heading and displays a location notice. The original PDF route checks the attachment digest before serving the verified bytes.
- The browser applies CSS Highlights to text-node ranges inside the verified block. It preserves links, formatted text, copying and surrounding content. Browsers without CSS Highlights retain the selected-block outline.

## Cache integrity and performance

The search path uses non-authoritative cache reads. Legacy fingerprints, model identities and the cache schema remain compatible. It queries legacy partitions only for fingerprints calculated from currently authorized passages. Newly computed embeddings use a separate, collection-keyed memory partition. Search calls no summary API. A warm semantic request uses one query embedding, with zero passage embedding requests when its vectors are already available.

Process-local projections are bounded by entry count and in-flight work. Extraction failures have a one-minute retry window. PDF extraction is tied to the collection, authorization scope, edition, file identity, OCR settings and content digest. A restart can repeat projection and PDF work. Search creates no persistent content index. Attachment hashing for signed page links can be expensive across several large results. Changes invalidate a source through the current inventory. A replaced PDF cannot silently retain the old page link. The remaining unsupported or partially extracted pages are reported as incomplete coverage.

Measure workstation and collection-specific performance with the [Windows guide](step104-search-operator.md). Separate early metadata availability, extraction wall time, ranking, embedding, authorized delivery and browser positioning. A passing fixture evaluates specific checks and leaves actual technician usefulness for operator validation.

## Future authenticated search API

A future read-only service could version structured search, edition metadata, immutable edition retrieval, source-location resolution and authorized original attachment access. Requests could carry query, language, permitted scope, filters and an opaque cursor. Responses could carry ID, language, revision, status when permitted, products, breadcrumb, original excerpt, match type, extraction quality and an opaque location reference. A PDF location could supply its physical page. Use a stale-reference response such as 409 and authorize every resolution independently.

The structured ranking contract, edition projection and revalidation rules are reusable. A remote adapter requires principal-to-scope authorization, credential rotation and revocation, per-operation authorization, rate limits, payload limits and content-minimizing audit records. Network membership alone supplies no application authorization. Preserve static API v1 and run compatibility tests before making any authenticated dynamic read contract public. Step 103 adds no external search listener.
