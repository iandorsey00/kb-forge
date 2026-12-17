# Bulk DOCX migration

Open **Create → Import article → Convert or resume a DOCX batch**. You can add up to ten `.docx` files to the collection's saved batch. KB Forge uses the local Pandoc executable on the computer running the workspace. A remote browser uploads the chosen files to that computer. Conversion requires no network service, cloud account, OCR package or additional Python or Node dependency.

1. Add the documents and select **Start queued conversions**. KB Forge processes one file at a time. A failed file reports its error in the batch.
2. Open a converted file for review. Check its rendered article, Markdown, metadata, images, and validation and duplicate findings. Assign the collection's language, document type and owner as needed.
3. Use **Save review and refresh preview** to keep edits for a later session. The batch can reopen the last saved review. A cancelled or interrupted conversion can be retried for that file.
4. Confirm **Create draft** or **Apply article update** for that file. For a possible duplicate, review the evidence and select the destination explicitly or authorize a separate copy. The preview shows the proposed ID and, for an update, the changes to the saved revision. If the saved article changes after preview, refresh and review it again.
5. Use **Clear saved batch** when the source copies and review notes can be removed. Applied articles stay in the collection.

Use **Cancel file** to stop one file or **Cancel pending conversions** to stop queued and running files. Completed proposals and saved review edits remain available. Cancellation does not undo a confirmed article write. If an article confirmation was interrupted, choose **Check confirmation outcome**. KB Forge checks the on-disk article, ID, receipt and any recovery snapshot. A write that was already applied is recorded against the same ID. An unapplied proposal needs a fresh confirmation. If the saved state is ambiguous, keep the batch and inspect its article and history before trying again.

## Conversion and storage

- Each source can be up to 16 MiB. The saved batch can contain up to 80 MiB of source data. Each Word package is limited to 256 entries, 48 MiB of expanded data, 64 XML levels and 150,000 XML nodes.
- Each file has a 60-second conversion deadline, a 256 MiB Pandoc heap ceiling, a 32 MiB Pandoc stack ceiling and an 8 MiB intermediate document limit. Proposal limits are 512 KiB of Markdown, 32 distinct embedded images, 8 MiB per image and 48 MiB total. The saved batch has a 256 MiB staging budget. The heap ceiling applies to Pandoc's managed heap. Total process RSS includes native libraries and the workspace.
- DOCX conversion uses Pandoc's sandbox. The importer reconstructs the Word ZIP from verified entries before handing it to Pandoc. Documents with externally linked resources such as images are rejected with a request to embed those resources. Supported ordinary links remain in the Markdown. Script-like destinations and local file links are removed. Media retained in the proposal use relative asset paths.
- Saved batches and unconfirmed Word source copies live in the workspace host's KB Forge user profile, scoped to the collection's location. They stay available across a browser reload or application restart under the same host and profile. Collection backup and publication cover confirmed articles. A collection moved to another path or restored on another host has its own staging area. Keep the original Word documents separately.
- Confirmed imports use permanent article IDs and the existing collection receipt and history. A material update keeps the article ID, advances its revision and creates a pre-update snapshot. Review and confirmation are individual file actions.

## Tables in Import review

Simple tables stay as Markdown tables. When a table has merged cells, nested tables, or another unsupported structure, KB Forge keeps readable cell text in source row and cell order and marks the file **Ready for table review**. The labels describe reading order. Compare merged regions, nested tables, and cell values against the Word original, then rebuild the table in Markdown where the layout matters.

If content could not be recovered, the batch marks **Table content missing** and Import shows a separate acknowledgment. Supply any missing content from the original, then select the acknowledgment before creating a draft or updating an article. Objects or images in a table converted to text may need to be added manually.

## Other fidelity limits

Review heading structure, lists, links, inline emphasis, bilingual text, and images. Embedded PNG, JPEG, GIF, WebP and SVG can be carried forward when Pandoc exposes a supported image. Image widths are converted to pixels or percentages, and the image keeps its intrinsic aspect ratio. Word page layout, headers, footers, comments and precise drawing placement are outside the Markdown proposal. Text boxes and embedded objects may require manual cleanup. Conversion takes the accepted text from tracked changes. Check the draft in KB Forge before publishing.

This increment is for DOCX. Text-based PDF migration and scanned PDF migration with local OCR come in later Milestone B increments.
