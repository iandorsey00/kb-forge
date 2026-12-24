"""Collection-scoped review state and one host-local document conversion worker."""

from contextlib import ExitStack
from hashlib import file_digest, sha256
import os
from pathlib import Path
import re
import shutil
from threading import Thread
from uuid import uuid4

from .docx import ConversionCancelled, convert_docx, converter_path
from .importing import MAX_SOURCE, Source, confirmation_record, load_sources, owns_import_lock
from .local_settings import LocalLockBusy, local_process_lock, native_io_path, user_config_directory
from .repository import read_mapping, write_json

MAX_FILES = 10
MAX_SOURCES = 80 * 1024 * 1024
MAX_STAGED = 256 * 1024 * 1024
RETRYABLE = {"failed", "cancelled", "interrupted"}
ACTIVE = {"running", "stopping"}
BATCH_ID = re.compile(r"[0-9a-f]{32}")
FILE_ID = re.compile(r"[0-9a-f]{64}")
BUSY = "A document conversion is already running. Try again when it finishes."
FORMATS = {".docx", ".pdf"}


def convert_document(source, filename, *, program, cancelled, ocr_language="", editable_layout=False):
    if Path(filename).suffix.lower() == ".pdf":
        from .pdf_import import convert_pdf

        options = {"editable_layout": True} if editable_layout else {}
        proposal, warnings, loss = convert_pdf(source, filename, cancelled=cancelled, ocr_language=ocr_language, **options)
        return proposal, warnings, "", loss
    if program is None:
        raise ValueError("Local Pandoc is unavailable. Install a compatible Pandoc and retry this file.")
    proposal, warnings, table_review = convert_docx(source, filename, program=program, cancelled=cancelled)
    return proposal, warnings, table_review, False


def write_document_proposal(folder, proposal):
    folder.mkdir()
    for name, content in proposal.editions.items():
        (folder / name).write_bytes(content)
    assets = folder / "assets"
    assets.mkdir()
    for name, content in proposal.assets.items():
        (assets / name).write_bytes(content)


class DocumentBatch:
    """One saved batch per collection, outside articles, backups and exports."""

    def __init__(self, collection, profile=None):
        # Keep the original profile location so saved DOCX imports still open.
        profile = Path(profile) if profile is not None else user_config_directory() / "docx-imports"
        identity = sha256(os.fsencode(os.path.normcase(str(collection)))).hexdigest()
        self.profile = native_io_path(profile)
        self.directory = self.profile / identity
        self.manifest = self.directory / "batch.json"

    def state_lock(self, *, timeout=0):
        self.profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory.mkdir(exist_ok=True, mode=0o700)
        return local_process_lock(self.directory / "state.lock", "The document batch is busy. Try again.", timeout=timeout)

    def batch_worker(self):
        return local_process_lock(self.directory / "worker.lock", BUSY)

    def converting(self):
        if not (self.directory / "worker.lock").is_file():
            return False
        try:
            with self.batch_worker():
                return False
        except LocalLockBusy:
            return True

    def load(self):
        return confirmation_record(self.manifest)

    def save(self, batch):
        write_json(self.manifest, batch)

    def collection_batch(self, identifier):
        batch = self.load()
        if not BATCH_ID.fullmatch(identifier) or batch.get("id") != identifier:
            raise ValueError("This document batch is unavailable. Open Import article to review the current batch.")
        return batch

    def item_path(self, batch, key):
        if not FILE_ID.fullmatch(key) or key not in batch["items"]:
            raise ValueError("Select a file from this document batch.")
        return self.directory / batch["id"] / key

    def review(self, batch, key):
        return confirmation_record(self.item_path(batch, key) / "review.json")

    def receipt(self, batch, key):
        return self.item_path(batch, key) / "confirmation.json"

    def select(self, batch_id, key):
        with self.state_lock():
            batch = self.collection_batch(batch_id)
            self.item_path(batch, key)
            if batch["selected"] != key:
                batch["selected"] = key
                self.save(batch)
            return batch

    def save_review(self, batch_id, key, generation, data):
        with self.state_lock():
            batch = self.collection_batch(batch_id)
            review = self.review(batch, key)
            if review.get("generation", "") != generation:
                raise ValueError("A review was saved in another tab. Reopen this file to see the latest version.")
            if self.receipt(batch, key).exists():
                raise ValueError("Check the outcome of the previous confirmation in the document batch.")
            write_json(self.item_path(batch, key) / "review.json", data)

    def source(self, batch, key):
        folder = self.item_path(batch, key)
        if batch["items"][key]["state"] != "ready":
            raise ValueError("Open a finished conversion to review its Markdown.")
        source, = load_sources(folder / "proposal").values()
        kind = Path(batch["items"][key]["name"]).suffix.lower().removeprefix(".")
        return Source(source.editions, source.assets, kind + ":" + batch["items"][key].get("source_sha", key))

    def upload(self, filename, data):
        suffix = Path(filename).suffix.lower()
        if (not 0 < len(data) <= MAX_SOURCE or suffix not in FORMATS
                or len(filename) > 240 or any(ord(char) < 32 or char in "/\\" for char in filename)):
            raise ValueError("Choose a DOCX or PDF file up to 16 MiB with a valid filename.")
        if suffix == ".pdf" and b"%PDF-" not in data[:1024]:
            raise ValueError("The selected file does not have a PDF header.")
        key = sha256(data).hexdigest()
        with self.state_lock():
            batch = self.load()
            if not batch:
                batch = {"id": uuid4().hex, "items": {}, "selected": ""}
            items = batch["items"]
            if key in items:
                return f"{filename} is already in this batch as {items[key]['name']}."
            total = sum(item["size"] for item in items.values())
            if len(items) >= MAX_FILES or total + len(data) > MAX_SOURCES:
                raise ValueError("The saved batch can hold 10 files and 80 MiB of source data. Finish or clear this batch first.")
            if self.staged_bytes(batch) + len(data) > MAX_STAGED:
                raise ValueError("The saved batch has reached its staging limit. Finish or clear this batch first.")
            items[key] = {"name": filename, "size": len(data), "state": "queued"}
            folder = self.item_path(batch, key)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ("source" + suffix)).write_bytes(data)
            self.save(batch)
            return f"Added {filename}."

    def staged_bytes(self, batch):
        # Reserve room for the bounded review text even before it is saved.
        return sum(item["size"] + item.get("proposal_size", 0) + 1280 * 1024 for item in batch["items"].values())

    def mark_interrupted(self):
        batch = self.load()
        if not batch or not any(item["state"] in ACTIVE for item in batch["items"].values()):
            return batch
        try:
            with self.batch_worker(), self.state_lock():
                batch = self.load()
                for key, item in batch.get("items", {}).items():
                    if item["state"] in ACTIVE:
                        item["state"] = "cancelled" if item["state"] == "stopping" else "interrupted"
                        shutil.rmtree(self.item_path(batch, key) / "proposal", ignore_errors=True)
                if batch:
                    self.save(batch)
        except LocalLockBusy:
            pass
        return batch

    def start(self, batch_id, retry="", *, ocr_language=None):
        from .pdf_import import OCR_LANGUAGES

        program = converter_path()
        with ExitStack() as leases:
            leases.enter_context(local_process_lock(self.profile / "conversion.lock", BUSY))
            leases.enter_context(self.batch_worker())
            with self.state_lock():
                batch = self.collection_batch(batch_id)
                if retry:
                    self.item_path(batch, retry)
                    if batch["items"][retry]["state"] not in RETRYABLE:
                        raise ValueError("Select a failed, cancelled or interrupted file to retry.")
                    queued = [batch["items"][retry]]
                else:
                    queued = [item for item in batch["items"].values() if item["state"] == "queued"]
                if not queued:
                    raise ValueError("Add documents or retry an interrupted conversion.")
                if program is None and all(Path(item["name"]).suffix.lower() == ".docx" for item in queued):
                    raise ValueError("Local Pandoc is unavailable. Install a compatible Pandoc and try again.")
                if ocr_language is None:
                    ocr_language = batch.get("ocr_language", "")
                if ocr_language not in OCR_LANGUAGES:
                    raise ValueError("Choose a supported local OCR language.")
                batch["ocr_language"] = ocr_language
                if retry:
                    batch["items"][retry]["state"] = "queued"
                self.save(batch)
            owned = leases.pop_all()
            worker = Thread(target=self.work, args=(owned, batch_id, program, retry, ocr_language),
                            name="kbforge-document-conversion", daemon=True)
            try:
                worker.start()
            except RuntimeError:
                owned.close()
                raise

    def cancel(self, batch_id, key=""):
        with self.state_lock():
            batch = self.collection_batch(batch_id)
            if key:
                self.item_path(batch, key)
            for identifier, item in batch["items"].items():
                if key and key != identifier:
                    continue
                if item["state"] == "queued":
                    item["state"] = "cancelled"
                if item["state"] == "running":
                    item["state"] = "stopping"
            self.save(batch)

    def discard(self, batch_id, repo):
        with self.batch_worker(), self.state_lock():
            batch = self.collection_batch(batch_id)
            for key in batch["items"]:
                intent = confirmation_record(self.receipt(batch, key))
                if intent and (intent["status"] != "committed" or owns_import_lock(repo, intent)):
                    raise ValueError("Check interrupted confirmations before clearing this batch.")
            shutil.rmtree(self.directory / batch_id)
            self.manifest.unlink()

    def work(self, leases, batch_id, program, retry, ocr_language):
        with leases:
            initial = self.collection_batch(batch_id)
            keys = [retry] if retry else list(initial["items"])
            for key in keys:
                with self.state_lock(timeout=60):
                    batch = self.collection_batch(batch_id)
                    item = batch["items"][key]
                    if item["state"] != "queued":
                        continue
                    item["state"] = "running"
                    item.pop("message", None)
                    self.save(batch)
                folder = self.item_path(batch, key)
                try:
                    suffix = Path(item["name"]).suffix.lower()
                    source = folder / ("source" + suffix)
                    with source.open("rb") as stream:
                        if (source.stat().st_size != item["size"]
                                or file_digest(stream, "sha256").hexdigest() != item.get("source_sha", key)):
                            raise ValueError("The staged document changed. Clear the batch and add the original again.")

                    def cancelled():
                        return self.load()["items"][key]["state"] == "stopping"

                    proposal, warnings, table_review, pdf_loss = self.convert_item(
                        item, source, program, cancelled, ocr_language,
                    )
                    self.finish(batch_id, key, proposal=proposal, warnings=warnings,
                                table_review=table_review, pdf_loss=pdf_loss)
                except ConversionCancelled:
                    self.finish(batch_id, key)
                except (ValueError, OSError) as error:
                    message = str(error) if isinstance(error, ValueError) else "The converter or staging files could not be accessed."
                    self.finish(batch_id, key, error=message)

    def convert_item(self, item, source, program, cancelled, ocr_language):
        return convert_document(source, item["name"], program=program, cancelled=cancelled, ocr_language=ocr_language)

    def finish(self, batch_id, key, *, proposal=None, warnings=(), table_review="", pdf_loss=False, error=""):
        with self.state_lock(timeout=60):
            batch = self.collection_batch(batch_id)
            item = batch["items"][key]
            folder = self.item_path(batch, key) / "proposal"
            if item["state"] == "stopping" or (proposal is None and not error):
                item["state"] = "cancelled"
            elif error:
                shutil.rmtree(folder, ignore_errors=True)
                item.update(state="failed", message=error)
            else:
                size = sum(map(len, proposal.editions.values())) + sum(map(len, proposal.assets.values()))
                if self.staged_bytes(batch) + size > MAX_STAGED:
                    item.update(state="failed", message="The batch reached its 256 MiB staging limit.")
                else:
                    shutil.rmtree(folder, ignore_errors=True)
                    write_document_proposal(folder, proposal)
                    item.update(state="ready", warnings=list(warnings), table_review=table_review,
                                pdf_loss=pdf_loss, proposal_size=size)
            self.save(batch)
