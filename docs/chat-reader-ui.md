# Ask this article in the review workspace

Use a trusted loopback [pilot workspace](chat.md) with an isolated collection. The workspace needs `KBFORGE_CHAT_READER=1` and the knowledge service needs `KNOWLEDGE_READER=1`. Both default to off. Keep the existing review key, dedicated service port and collection scope. The optional `KBFORGE_CHAT_DRAFTS=1` includes unapproved drafts. Anyone with workspace access can read the workspace. This switch controls which editions may be used for assistance.

## Technician workflow

1. Open the relevant edition from Catalog. Inspect the original publication or its original PDF immediately. This uses the existing workspace rendering path and makes zero model calls. Check the language, revision, product and approval status. For an original-only task, stop here and record the decision before opening the panel.
2. For an assisted task, select **Ask this article** or **向本文提问** in the article toolbar. The panel uses the open edition's language and the workspace palette. Review the product labels alongside any qualifications in the body. A label alone does not establish compatibility. For a long article, choose a uniquely named section. Repeated headings are ambiguous and cannot be selected individually.
3. Enter a question and choose **Ask** or press Ctrl or Command + Enter. Follow-ups stay on this edition. Up to four previous questions accompany the current question. The panel reserves a slot for an unresolved safety report during follow-ups, including after a section change. Read through the end of the sequence, including any content below **More below**. Confirm conditions, prerequisites and resolution before acting. Safety notices can use a separately identified, authorized source. Refer consequential decisions to an authorized person.
4. Expand **Source** next to a claim for the excerpt and edition. **Open source** jumps to the corresponding heading in the already rendered article when possible. **Read original** returns to the article itself. A separate safety edition or PDF opens in a new tab. Compare revision numbers before relying on a newly opened link, which loads the current file. **Copy answer** preserves literal references such as `[1]` in documentary text. **Copy with citations** adds application source numbers and revision links. Both copy potentially sensitive material to the local clipboard only on request.
5. **Cancel** aborts the browser request. A provider already processing a question may finish. **Retry** resubmits the retained question. Changing sections clears the displayed thread. **Clear** closes the panel, **Change article** opens Catalog and **Open Chat** goes to ordinary Chat. Refresh or navigation discards the conversation. Reopen the edition after an access or revision change. Close tabs when review ends.

The panel posts only to `/chat/reader` using the same-origin form token, a versioned locator and the review workspace. Access failures cannot initiate an ordinary Chat query. If only the workspace switch is enabled, a service rejection can occur on submission. The panel does not store conversations or send an evaluation credential. Published sites do not expose this panel or its assets.

Remove the two environment variables or set each to `0` and restart the respective pilot processes. Keep existing article data and AI caches intact.

## Browser verification

These captures use fictional material, Chromium 156 on Linux, the actual HTTP workspace and knowledge service, and the simulated writer from `tools/reader_trial.py`. The [desktop view](images/reader-desktop.png) shows a documentary answer and an expanded citation. The [tablet view](images/reader-tablet.png) shows a follow-up. The [phone view](images/reader-phone.png) shows a Chinese procedure in a dark workspace.

| Width × height in CSS pixels | Observation |
| --- | --- |
| 1360 × 940 | English, original and assistance side by side |
| 768 × 1024 | Stacked view and follow-up |
| 390 × 844 | Simplified Chinese, nested steps and citation disclosures |
| 320 × 650 | Horizontal fit and continuation control |

The original timer starts at navigation. The answer timer starts at submission. Each ends on the browser's first observed viewport intersection with the article or the first answer claim, or the notice for a withheld response. These local observations can include rendering and scrolling delays. They do not measure PDF download completion, model latency alone or time to a correct decision. In the English captures the original was visible at 258 ms, the first assisted response at 1,158 ms and the follow-up at 57 ms. These are individual simulated observations. Collect decision times and correctness separately.

With Pandoc, Chrome, websocket-client and the usual test dependencies installed, run from the checkout. Set `KBFORGE_CHROME` to the installed executable. The browser harness creates a disposable collection.

~~~powershell
python -B -m unittest discover -s tests -p "test_browser.py" -k test_reader -v
python -B -m unittest discover -s tests -p "test_chat_reader_routes.py" -v
~~~

The live integration check exercises both HTTP boundaries, a bounded section of a longer article, an independent safety source, changed revisions, revocation during inference, disabled controls and refresh. A separate browser double holds late responses after cancellation, changes source scope, injects untrusted text and checks copy behavior. The route checks also exercise an actual temporary publication. No real hardware or private corpus is used.
