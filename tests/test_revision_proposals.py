"""Exercise the private Markdown round trip with fictional articles."""

import base64
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode
from zipfile import ZipFile

from kbforge import revision_proposals as proposals
from kbforge.app import Handler
from kbforge.article_changes import recover_article_update
from kbforge.history import history_entries
from kbforge.repository import Repository, load_article, save_article

EXAMPLE = Path(__file__).resolve().parents[1] / "example"
FIRST = "FIELD-000001"
SECOND = "FIELD-000002"
EN = "en-US"
ZH = "zh-CN"


def edited_zip(export, edits, extra=(), *, prefix=""):
    output = BytesIO()
    with ZipFile(BytesIO(export)) as original, ZipFile(output, "w") as result:
        result.writestr(prefix + proposals.MANIFEST, original.read(proposals.MANIFEST))
        for (article_id, language), revise in edits.items():
            name = f"markdown/{article_id}/{language}.md"
            result.writestr(prefix + name, revise(original.read(name).decode("utf-8")))
        for name, content in extra:
            result.writestr(name, content)
    return output.getvalue()


def append(text):
    return text + "\nProposed guidance for the fictional office.\n"


class RevisionProposalTest(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())) / "collection"
        shutil.copytree(EXAMPLE, root)
        self.repo = Repository(root)
        self.article = self.repo.article_path(FIRST, EN)
        self.translation = self.repo.article_path(FIRST, ZH)
        self.other = self.repo.article_path(SECOND, EN)

    def state(self, batch):
        return proposals.read_batch(self.repo, batch)[0]

    def decide(self, batch, article_id, decision="approved"):
        generation = str(self.state(batch)["generation"])
        proposals.decide(self.repo, batch, generation, article_id, decision)

    def stage(self, edits):
        batch, export = proposals.create_export(self.repo, [], all_editions=True)
        proposals.stage_upload(self.repo, batch, "0", edited_zip(export, edits))
        return batch

    def apply(self, batch):
        generation = str(self.state(batch)["generation"])
        return proposals.apply_approved(self.repo, batch, generation, "Reviewed fictional guidance")

    def test_full_export_includes_draft_and_retired_editions(self):
        retired = self.repo.article_path("FIELD-000003", ZH)
        metadata, body = load_article(retired)
        save_article(retired, {**metadata, "status": "retired"}, body, raw_body=True)
        batch, export = proposals.create_export(self.repo, [], all_editions=True)
        editions = {f"markdown/{path.parent.name}/{path.name}": (path.read_bytes(), metadata["revision"])
                    for path, metadata, _, _ in self.repo.scan()}
        self.assertIn("markdown/FIELD-000004/en-US.md", editions)
        self.assertIn("markdown/FIELD-000003/zh-CN.md", editions)
        with ZipFile(BytesIO(export)) as archive:
            self.assertCountEqual(archive.namelist(), [proposals.MANIFEST, *editions])
            manifest = json.loads(archive.read(proposals.MANIFEST))
            self.assertEqual(manifest["batch"], batch)
            self.assertEqual(manifest["editions"], {name: revision for name, (_, revision) in editions.items()})
            for name, (source, _) in editions.items():
                self.assertEqual(archive.read(name), source)

    def test_contents_cleanup_stages_only_recognized_article_lists(self):
        metadata, body = load_article(self.article)
        contents = ("## Contents\n\n- [Symptoms](#symptoms)\n"
                    "  - [Procedure](#procedure)\n\n"
                    "**Table of Contents**\n\nVerification ........ 3\n")
        save_article(self.article, metadata, contents + body, raw_body=True)
        other_meta, other_body = load_article(self.other)
        save_article(self.other, other_meta,
                     "## Contents\n\nThe carton includes one power cable.\n" + other_body, raw_body=True)
        unchanged = self.other.read_bytes()
        original = self.article.read_bytes()
        batch = proposals.propose_contents_cleanup(self.repo)
        self.assertEqual(set(self.state(batch)["articles"]), {FIRST})
        self.assertEqual(self.article.read_bytes(), original)
        self.decide(batch, FIRST)
        self.assertEqual(self.apply(batch), 1)
        self.assertEqual(load_article(self.article)[1].strip(), body.strip())
        self.assertEqual(self.other.read_bytes(), unchanged)
        self.assertEqual(proposals.propose_contents_cleanup(self.repo), "")

    def test_persists_review_and_applies_only_approved_articles(self):
        originals = {path: load_article(path) for path in (self.article, self.translation, self.other)}
        batch = self.stage({(FIRST, EN): append, (FIRST, ZH): append, (SECOND, EN): append})
        self.assertEqual({path: load_article(path) for path in originals}, originals)
        self.decide(batch, FIRST)
        self.decide(batch, SECOND, "rejected")
        self.repo = Repository(self.repo.root)
        self.assertEqual(self.state(batch)["articles"][FIRST]["decision"], "approved")
        self.assertEqual(self.apply(batch), 1)
        for path in (self.article, self.translation):
            current, body = load_article(path)
            metadata, original_body = originals[path]
            self.assertEqual(current, {**metadata, "revision": metadata["revision"] + 1,
                                       "updated_on": current["updated_on"]})
            self.assertEqual(body, append(original_body))
        self.assertEqual(load_article(self.other), originals[self.other])
        ((_, snapshot, record),) = history_entries(self.repo, FIRST)
        self.assertEqual(record["summary"], "Reviewed fictional guidance")
        self.assertEqual(load_article(snapshot / self.article.name), originals[self.article])
        self.assertEqual(load_article(snapshot / self.translation.name), originals[self.translation])
        self.assertEqual(self.state(batch)["articles"][FIRST]["decision"], "applied")
        with self.assertRaisesRegex(ValueError, "Approve at least one"):
            self.apply(batch)

    def test_conflict_after_review_blocks_entire_set_then_allows_unaffected_article(self):
        batch = self.stage({(FIRST, EN): append, (SECOND, EN): append})
        self.decide(batch, FIRST)
        self.decide(batch, SECOND)
        # Changes in either language edition can affect the article being approved.
        metadata, body = load_article(self.translation)
        save_article(self.translation, metadata, body + "\nAn intervening edit.\n", raw_body=True)
        originals = {path: path.read_bytes() for path in (self.article, self.translation, self.other)}
        with self.assertRaises(proposals.ReviewBlocked) as failure:
            self.apply(batch)
        self.assertEqual(failure.exception.issues, [(FIRST, proposals.STALE_ARTICLE)])
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)
        self.assertEqual(history_entries(self.repo, FIRST), [])
        self.decide(batch, FIRST, "pending")
        with self.assertRaisesRegex(ValueError, "changed since export"):
            self.decide(batch, FIRST)
        self.assertEqual(self.apply(batch), 1)
        self.assertEqual(self.article.read_bytes(), originals[self.article])
        self.assertIn("Proposed guidance", load_article(self.other)[1])

    def test_invalid_archive_metadata_and_broken_reference(self):
        batch, export = proposals.create_export(self.repo, [f"{FIRST}/{EN}"])
        forbidden = (
            (edited_zip(export, {(FIRST, EN): lambda text: text.replace(
                '"language": "en-US"', '"language": "zh-CN"')}), "front matter"),
            (edited_zip(export, {}, extra=[("../unsafe.md", "synthetic")]), "unexpected entries|Unexpected"),
            (edited_zip(export, {(FIRST, EN): lambda text: text}), "no Markdown changes"),
        )
        for archive, message in forbidden:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                proposals.stage_upload(self.repo, batch, "0", archive)
        self.assertEqual(self.state(batch)["stage"], "exported")
        invalid = append("![Missing device image](assets/missing.svg)")
        proposals.stage_upload(self.repo, batch, "0", edited_zip(export, {(FIRST, EN): lambda text: text + invalid}))
        with self.assertRaisesRegex(ValueError, "batch changed"):
            proposals.decide(self.repo, batch, "0", FIRST, "approved")
        self.decide(batch, FIRST)
        original = self.article.read_bytes()
        with self.assertRaises(proposals.ReviewBlocked) as failure:
            self.apply(batch)
        self.assertIn("missing.svg", failure.exception.issues[0][1])
        self.assertEqual(self.article.read_bytes(), original)

    def test_upload_uses_the_folder_containing_the_manifest(self):
        batch, export = proposals.create_export(self.repo, [f"{FIRST}/{EN}"])
        prefix = "Windows export (1)/Edited articles/"
        entries = [(name, b"") for name in ("Windows export (1)/", prefix, prefix + "markdown/",
                                            prefix + f"markdown/{FIRST}/")]
        changes = {(FIRST, EN): append}
        with ZipFile(BytesIO(export)) as archive:
            manifest = archive.read(proposals.MANIFEST)
        invalid_uploads = (
            (edited_zip(export, changes, [(proposals.MANIFEST, manifest)], prefix=prefix), "exactly one manifest"),
            (edited_zip(export, changes, [("markdown/", b"")], prefix=prefix), "Unexpected proposal ZIP entry"),
            (edited_zip(export, changes, prefix="../Edited articles/"), "unsafe ZIP path"),
        )
        for archive, message in invalid_uploads:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                proposals.stage_upload(self.repo, batch, "0", archive)
        other_batch, other_export = proposals.create_export(self.repo, [f"{FIRST}/{EN}"])
        with self.assertRaisesRegex(ValueError, "upload this ZIP to its export batch"):
            proposals.stage_upload(self.repo, other_batch, "0", edited_zip(export, changes, prefix=prefix))
        self.assertEqual(self.state(other_batch)["stage"], "exported")

        proposals.stage_upload(self.repo, batch, "0", edited_zip(export, changes, entries, prefix=prefix))
        state = self.state(batch)
        self.assertEqual(state["articles"][FIRST]["decision"], "pending")
        self.decide(batch, FIRST)
        self.assertEqual(self.apply(batch), 1)
        self.assertIn("Proposed guidance", load_article(self.article)[1])

    def test_batch_state_and_article_files_roll_back_together(self):
        batch = self.stage({(FIRST, EN): append, (SECOND, EN): append})
        self.decide(batch, FIRST)
        self.decide(batch, SECOND)
        state = proposals.batch_path(self.repo, batch)
        before = {path: path.read_bytes() for path in (self.article, self.other, state)}
        replace = os.replace

        def fail_at_state(source, target):
            if target == state and Path(source).suffix == ".new":
                raise OSError("synthetic failure while saving review state")
            replace(source, target)

        with patch("kbforge.article_changes.os.replace", side_effect=fail_at_state):
            with self.assertRaisesRegex(OSError, "synthetic failure"):
                self.apply(batch)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertEqual(history_entries(self.repo, FIRST), [])
        self.assertEqual(self.apply(batch), 2)

    def test_interrupted_batch_recovers_with_approvals_intact(self):
        batch = self.stage({(FIRST, EN): append})
        self.decide(batch, FIRST)
        state = proposals.batch_path(self.repo, batch)
        original = self.article.read_bytes()
        replace = os.replace

        def break_install_and_rollback(source, target):
            if (target == state and Path(source).suffix == ".new") or (
                target == self.article and Path(source).suffix == ".undo"
            ):
                raise OSError("synthetic interrupted write")
            replace(source, target)

        with patch("kbforge.article_changes.os.replace", side_effect=break_install_and_rollback):
            with self.assertRaisesRegex(ValueError, "requires recovery"):
                self.apply(batch)
        self.assertNotEqual(self.article.read_bytes(), original)
        self.repo = Repository(self.repo.root)
        self.assertTrue(recover_article_update(self.repo))
        self.assertEqual(self.article.read_bytes(), original)
        self.assertEqual(self.state(batch)["articles"][FIRST]["decision"], "approved")
        self.assertEqual(self.apply(batch), 1)

    def test_workspace_export_import_review_and_apply(self):
        class MemoryHandler(Handler):
            def setup(self):
                self.rfile = BytesIO(self.request)
                self.wfile = BytesIO()

            def finish(self):
                self.response = self.wfile.getvalue()

            def log_message(self, fmt, *args):
                pass

        server = SimpleNamespace(server_address=("127.0.0.1", 8765), server_port=8765, write_lock=Lock())

        def request(method, path, fields=None, *, status=200):
            data = urlencode(fields or {}, doseq=True).encode()
            raw = (f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n"
                   f"Content-Length: {len(data)}\r\nContent-Type: application/x-www-form-urlencoded\r\n\r\n")
            response = MemoryHandler(self.repo, "test-token", raw.encode() + data, ("127.0.0.1", 12345), server).response
            headers, body = response.split(b"\r\n\r\n", 1)
            self.assertTrue(headers.startswith(f"HTTP/1.0 {status} ".encode()), body)
            return headers, body

        self.assertIn(b"Export selected Markdown", request("GET", "/catalog")[1])
        fields = {"edition": [f"{FIRST}/{EN}", f"{FIRST}/{ZH}"]}
        request("POST", "/revision-proposals/export", fields, status=403)
        headers, export = request("POST", "/revision-proposals/export", {"_token": "test-token", **fields})
        self.assertIn(b"application/zip", headers)
        self.assertEqual(len(proposals.batch_ids(self.repo)), 1)
        batch, = proposals.batch_ids(self.repo)
        path = f"/revision-proposals?batch={batch}"
        self.assertEqual(request("GET", f"/revision-proposals/download?batch={batch}")[1], export)

        def submit(generation, status=303, **fields):
            return request("POST", "/revision-proposals", {"_token": "test-token", "batch": batch,
                           "generation": generation, **fields}, status=status)

        data = edited_zip(export, {(FIRST, EN): lambda text: append(text) + "<script>synthetic</script>\n"})
        submit("0", action="upload", file_data=base64.urlsafe_b64encode(data).decode())
        self.assertIn(b"Pending review", request("GET", path)[1])
        detail = request("GET", f"{path}&article={FIRST}")[1]
        self.assertIn(b"Approve article", detail)
        self.assertIn(b"&lt;script&gt;synthetic&lt;/script&gt;", detail)
        self.assertNotIn(b"<script>synthetic</script>", detail)
        submit("1", action="decide", article=FIRST, decision="approved")
        self.repo = Repository(self.repo.root)
        self.assertIn(b"Apply 1 approved article", request("GET", path)[1])
        submit("2", action="apply", note="Reviewed in the workspace")
        self.assertRegex(request("GET", path)[1].decode(), re.compile(r'status-chip">Applied'))
        self.assertIn("Proposed guidance", load_article(self.article)[1])
