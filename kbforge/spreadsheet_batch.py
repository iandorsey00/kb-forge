"""Private, resumable review of spreadsheet rows on the collection host."""

from hashlib import sha256
from pathlib import Path, PurePosixPath
import shutil
from uuid import uuid4

from .document_batches import DocumentBatch, MAX_FILES, MAX_SOURCES, MAX_STAGED, convert_document
from .importing import (MAX_SOURCE, Source, digest, filesystem_link, import_receipts, install_import,
                        portable_markdown, recover_import_confirmation)
from .repository import LIST_FIELDS, article_source
from .spreadsheet import candidate_stream, enumerate_pdfs, local_path, match_rows, read_workbook

ACTIVE_ROWS = {"queued", "running", "stopping", "ready", "failed", "cancelled", "interrupted"}
COMPLETE = {"committed", "reused", "skipped"}


def workbook_fingerprint(path):
    if not path.is_file() or filesystem_link(path):
        raise ValueError("Choose a regular local workbook.")
    with path.open("rb") as stream:
        data = stream.read(MAX_SOURCE + 1)
    if not 0 < len(data) <= MAX_SOURCE:
        raise ValueError("Use a workbook up to 16 MiB.")
    return sha256(data).hexdigest()


def preview_matches(workbook, roots, worksheet, column, title_column, first_row):
    workbook = local_path(workbook)
    roots = [local_path(value) for value in roots]
    before = workbook_fingerprint(workbook)
    rows = read_workbook(workbook, worksheet, column, title_column, first_row)
    if workbook_fingerprint(workbook) != before:
        raise ValueError("The workbook changed during preview.")
    candidates = enumerate_pdfs(roots)
    return {"workbook": str(workbook), "workbook_sha": before, "roots": list(map(str, roots)),
            "candidates": candidates, "items": {row["key"]: row for row in match_rows(rows, candidates)}}


def draft_defaults(repo, template):
    configured = repo.config.get("spreadsheet_import", {})
    if not isinstance(configured, dict):
        raise ValueError("spreadsheet_import must contain collection defaults.")
    allowed = {"author", "owner", "language", "type", *LIST_FIELDS}
    if configured.keys() - allowed:
        raise ValueError("Spreadsheet defaults support author, owner, language, type, and collection taxonomy.")
    options = {"language": repo.config["languages"][0], "type": "article" if "article" in repo.templates
               else next(iter(repo.templates)), **configured}
    if template:
        options["type"] = template
    for key, value in options.items():
        if key in LIST_FIELDS:
            if not isinstance(value, list) or any(not isinstance(part, str) for part in value):
                raise ValueError(f"Spreadsheet default {key} must be a list of names.")
        elif not isinstance(value, str) or len(value) > 240:
            raise ValueError(f"Spreadsheet default {key} must be text.")
    if options["type"] not in repo.templates or options["language"] not in repo.config["languages"]:
        raise ValueError("Choose a configured spreadsheet document type and language.")
    return options


class SpreadsheetBatch(DocumentBatch):
    def __init__(self, repo, profile=None):
        super().__init__(repo.root, profile)
        self.directory = self.directory.with_name(self.directory.name + "-spreadsheet")
        self.manifest = self.directory / "batch.json"
        self.repo = repo

    def save_matches(self, preview, expected):
        if expected != digest(preview):
            raise ValueError("The workbook or PDF matches changed. Review a fresh preview.")
        with self.state_lock():
            if self.load():
                raise ValueError("Finish or archive the existing spreadsheet batch first.")
            batch = {"id": uuid4().hex, "selected": "", **preview}
            self.save(batch)
            return batch

    def archive_batch(self, batch_id):
        with self.batch_worker(), self.state_lock():
            batch = self.collection_batch(batch_id)
            if any(item["state"] not in COMPLETE for item in batch["items"].values()):
                raise ValueError("Finish, recover, or skip each row before archiving the batch.")
            folder = self.directory / batch_id
            folder.mkdir(exist_ok=True)
            # Keep the private provenance and approval receipts available after the next import.
            self.manifest.rename(folder / "batch.json")

    def staged_bytes(self, batch):
        return sum(item["size"] + item.get("proposal_size", 0) + 1280 * 1024
                   for item in batch["items"].values() if item["state"] in ACTIVE_ROWS)

    def candidate_data(self, batch, selected):
        item = batch["candidates"].get(selected)
        if not item or not 0 < item["size"] <= MAX_SOURCE:
            raise ValueError("Choose a listed PDF of at most 16 MiB.")
        with candidate_stream(batch["roots"], item) as stream:
            data = stream.read(MAX_SOURCE + 1)
        if len(data) != item["size"] or b"%PDF-" not in data[:1024]:
            raise ValueError("The selected file changed or does not have a valid PDF header.")
        return data

    def stage_row(self, batch_id, key, selected, template=""):
        with self.state_lock():
            batch = self.collection_batch(batch_id)
            folder = self.item_path(batch, key)
            row = batch["items"][key]
            if row["state"] in ACTIVE_ROWS | COMPLETE or self.receipt(batch, key).exists():
                raise ValueError("This row already has a staged source or saved outcome.")
            if workbook_fingerprint(Path(batch["workbook"])) != batch["workbook_sha"]:
                raise ValueError("The workbook changed. Use the workbook you reviewed.")
            data = self.candidate_data(batch, selected)
            fingerprint = sha256(data).hexdigest()
            prior = import_receipts(self.repo).get("pdf:" + fingerprint, [])
            row.update(selected=selected, source_sha=fingerprint)
            if prior:
                live = {path.parent.name for path, _, _, error in self.repo.scan() if not error}
                matched = [article for article in prior if article in live]
                if len(matched) != 1:
                    raise ValueError("An exact PDF was previously imported. Resolve its saved article before staging a copy.")
                article = next(path for path, _, _, error in self.repo.scan()
                               if not error and path.parent.name == matched[0])
                row.update(state="reused", article_id=matched[0], language=article.stem,
                           name=PurePosixPath(batch["candidates"][selected]["name"]).name)
                self.save(batch)
                return
            active = [item for item in batch["items"].values() if item["state"] in ACTIVE_ROWS]
            if any(item.get("source_sha") == fingerprint for item in active):
                raise ValueError("Another row has these exact PDF bytes. Finish that row first, then reuse its draft.")
            if (len(active) >= MAX_FILES or sum(item["size"] for item in active) + len(data) > MAX_SOURCES
                    or self.staged_bytes(batch) + len(data) + 1280 * 1024 > MAX_STAGED):
                raise ValueError("Finish the current staged rows before adding more. The document batch limits apply.")
            defaults = draft_defaults(self.repo, template)
            name = PurePosixPath(batch["candidates"][selected]["name"]).name
            row.update(state="queued", size=len(data), name=name, defaults=defaults,
                       original=self.repo.templates[defaults["type"]].get("presentation") == "original-pdf")
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "source.pdf").write_bytes(data)
            self.save(batch)

    def verify(self, batch, key):
        row = batch["items"][key]
        if workbook_fingerprint(Path(batch["workbook"])) != batch["workbook_sha"]:
            raise ValueError("The workbook changed after review.")
        data = self.candidate_data(batch, row["selected"])
        staged = self.item_path(batch, key) / "source.pdf"
        if (sha256(data).hexdigest() != row["source_sha"] or not staged.is_file() or filesystem_link(staged)
                or staged.stat().st_size != row["size"] or sha256(staged.read_bytes()).hexdigest() != row["source_sha"]):
            raise ValueError("The selected PDF changed after review.")

    def convert_item(self, item, source, program, cancelled, ocr_language):
        if item["original"]:
            from .pdf_import import read_pdf, text_tools
            from .docx import ConversionCancelled
            from time import monotonic

            deadline = monotonic() + 60

            def check():
                if cancelled():
                    raise ConversionCancelled
                if monotonic() >= deadline:
                    raise ValueError("Original PDF verification timed out.")

            tools = text_tools()
            if not all(tools.values()):
                raise ValueError("Install the Poppler PDF tools on the workspace host.")
            read_pdf(source, tools, check)
            metadata = {"title": Path(item["name"]).stem[:200], "original_pdf": "original.pdf"}
            body, assets, warnings, loss = "", {"original.pdf": source.read_bytes()}, [], False
        else:
            proposal, warnings, _, loss = convert_document(
                source, item["name"], program=program, cancelled=cancelled, ocr_language=ocr_language, editable_layout=True,
            )
            metadata, body = portable_markdown(proposal.editions["source.md"])
            assets = proposal.assets
        if item["title"]:
            metadata["title"] = item["title"]
        metadata.update(item["defaults"])
        return Source({"source.md": article_source(metadata, body, raw_body=True).encode()}, assets), warnings, "", loss

    def skip_row(self, batch_id, key):
        with self.batch_worker(), self.state_lock():
            batch = self.collection_batch(batch_id)
            folder = self.item_path(batch, key)
            row = batch["items"][key]
            if row["state"] in COMPLETE or self.receipt(batch, key).exists():
                raise ValueError("A row with a saved outcome cannot be skipped.")
            row["state"] = "skipped"
            self.save(batch)
            if folder.is_dir():
                shutil.rmtree(folder)

    def complete(self, batch, key, receipt):
        item = batch["items"][key]
        item.update(state="committed", article_id=receipt["article_id"], language=receipt["language"])
        self.save(batch)
        folder = self.item_path(batch, key)
        shutil.rmtree(folder / "proposal", ignore_errors=True)
        (folder / "source.pdf").unlink(missing_ok=True)

    def recover_row(self, batch_id, key):
        with self.state_lock():
            batch = self.collection_batch(batch_id)
            confirmation = self.receipt(batch, key)
            result = recover_import_confirmation(self.repo, confirmation)
            if result.get("status") == "committed":
                self.complete(batch, key, result)
            return result

    def confirm(self, batch_id, key, values):
        with self.state_lock():
            batch = self.collection_batch(batch_id)
            row = batch["items"][key]
            confirmation = self.receipt(batch, key)
            if confirmation.exists():
                raise ValueError("Check the previous confirmation before applying this row again.")
            review = self.review(batch, key)
            if (values.get("confirm") != "yes" or not review.get("signature")
                    or review["generation"] != values.get("review_generation")
                    or review["signature"] != values.get("plan_signature")):
                raise ValueError("Approve the current saved preview before creating a draft.")
            if row.get("pdf_loss") and values.get("ack_pdf_loss") != "yes":
                raise ValueError("Acknowledge uncertain or missing PDF content before confirming.")
            separate = values.get("separate") == "yes"
            reason = values.get("separate_reason", "").strip()
            if separate and not 1 <= len(reason) <= 1000:
                raise ValueError("Record why these possible duplicates should be kept separately.")

            def verify_input():
                self.verify(batch, key)
                if import_receipts(self.repo).get("pdf:" + row["source_sha"]):
                    raise ValueError("These exact PDF bytes already have an import receipt. Recheck this row.")

            plan = install_import(self.repo, self.source(batch, key), expected=review["signature"],
                                  separate=separate, review_reason=reason if separate else "", confirmation=confirmation,
                                  verify_input=verify_input, **review["options"])
            self.complete(batch, key, {"article_id": plan.article_id, "language": next(iter(plan.editions))})
