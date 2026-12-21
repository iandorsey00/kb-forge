# Bulk PDF migration

[简体中文](pdf-migration.zh-CN.md)

Open **Create → Import article → Convert or resume a document batch**. A saved batch can contain DOCX and PDF files. When using a remote browser, the files are uploaded to the workspace host. The source copies and saved reviews stay in that host's KB Forge user profile, scoped to the collection. Keep the originals separately. Collection backups and publication use the confirmed articles.

## Local conversion tools

- For PDFs with selectable text, install Poppler's `pdfinfo`, `pdftotext` and `pdfimages` on the workspace host and make them available on its PATH.
- Install `requirements-pdf.txt` to inspect PDF drawing operations. Without a completed graphics check, the review asks you to compare the original before confirming.
- For scanned pages, also install Poppler's `pdftoppm` and Tesseract with the local English (`eng`) or Simplified Chinese (`chi_sim`) model. For a mixed Chinese and English scan, start with Simplified Chinese and verify both languages. If the models are in a custom directory, set `TESSDATA_PREFIX` for the workspace process and verify it can list the installed packs with `tesseract --list-langs`.
- PDF migration works offline with the installed tools and models. The app does not download language packs. These tools are optional for installing or running KB Forge and are separate from the PDF publishing dependencies.

## Review and confirm

1. Add the PDFs. The **Local OCR for PDF scan pages** setting starts at **Off** for a new batch. Choose a language before starting if you expect scans or a mix of scans and text. KB Forge uses text from the PDF first and sends blank or sparsely labeled scan pages to OCR when enabled.
2. Select **Start queued conversions**. One worker processes one file at a time. Use **Cancel file** or **Cancel pending conversions** to stop work. Retry a failed, cancelled, or interrupted file from the batch. A scan rejected with OCR off can be retried with a language selected.
3. Open **Review**. Check the page labels against the original PDF's page order. **Check PDF conversion** flags detected missing or uncertain content. The review identifies affected pages where possible, including unrecovered pages, omitted raster images, detected vector graphics, and approximate or low-confidence OCR. Correct the text and rebuild anything the article needs. A completed proposal is kept for review. Changing the OCR setting affects new conversions and retries.
4. Use **Save review and refresh preview** to resume later. Review the rendered proposal, validation, and possible duplicates. Explicitly confirm **Create draft** or **Apply article update** for that file. If the review flags missing or uncertain content, acknowledge it before confirming. Updates retain the article ID, keep a recovery snapshot, and require a fresh review if the saved revision changed. If confirmation is interrupted, use **Check confirmation outcome** before trying again.

## Fidelity and limits

The proposal contains editable text arranged by source page. Review columns, reading order, tables, styled text, labels inside illustrations, and links. PDF graphics, raster images, page design, and original link targets are outside the Markdown proposal. OCR may misread clean scans and retain low-confidence words. It may miss image-only text on a page that already has substantial selectable text. Compare the results to the original, especially numbers, units, safety instructions, and bilingual labels. A file with no usable recovered text fails conversion.

Files must be unencrypted and at most 16 MiB and 100 pages. A batch holds up to 10 files and 80 MiB of source copies. Each PDF has a 60-second conversion limit and a 512 KiB Markdown limit. OCR covers up to 20 pages per file and processes bounded grayscale page images. Split larger files before adding them.

Each native tool runs in a separate process with bounded output. The 512 MiB memory limit applies to virtual memory on Linux, committed job memory on Windows, and resident memory on macOS. On macOS, KB Forge samples the resident set during conversion and rejects the output if the operating system reports a peak above the limit. Limits apply at the process boundary. Individual decoded PDF streams have no separate counters.
