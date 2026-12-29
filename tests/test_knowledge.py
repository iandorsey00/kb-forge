"""The public edition contract, private diagnostics and a trusted offline consumer."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import unquote

from docs import offline
from kbforge import app
from kbforge.knowledge import knowledge_report
from kbforge.publishing import export_html, render_body_parts, SearchText
from kbforge.repository import Repository, load_article, save_article
from kbforge.site_release import active_release, load_release, publish_site, rollback_site

FIXTURE = Path(__file__).parent / "fixtures" / "lumen"
EN = ("LAMP-0001", "en-US")
ZH = ("LAMP-0001", "zh-CN")


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = Repository(shutil.copytree(FIXTURE, self.root / "collection"))
        self.cache = self.root / "index.json"

    def change(self, key, content=None, **fields):
        path = self.repo.article_path(*key)
        meta, body = load_article(path)
        save_article(path, {**meta, **fields}, body if content is None else content)

    def export(self, name="site"):
        site = self.root / name
        export_html(self.repo, site, include_pdfs=False, include_api=True)
        return site

    def test_bilingual_outline_and_backwards_compatibility(self):
        site = self.export()
        first = offline.synchronize(site, self.cache)
        self.assertEqual(set(first), {EN, ZH, ("LAMP-0002", "en-US")})
        self.assertEqual(first, offline.synchronize(self.export("repeat"), self.cache))
        for key, label in [(EN, "Flicker"), (ZH, "闪烁")]:
            digest, doc = first[key]
            raw = (site / f"api/v1/articles/{key[0]}/{key[1]}.json").read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), digest)
            self.assertNotIn("pdf", doc)
            self.assertEqual(doc["groups"]["products"], ["Lumen 7"])
            self.assertNotIn("owner", doc)
            path = self.repo.article_path(*key)
            legacy = SearchText()
            legacy.feed(render_body_parts(self.repo, path, load_article(path)[1], str, contents_depth=3)[0])
            self.assertEqual(doc["text"], "".join(legacy.parts).strip())
            self.assertNotIn("Fictional Lamp Workshop", doc["text"])
            html = (site / doc["html"]).read_text(encoding="utf-8")
            sections = doc["sections"]
            self.assertEqual([s["level"] for s in sections], [0, 2, 2, 3, 3, 4, 4, 2])
            self.assertEqual(sections[2]["text"], "")
            self.assertEqual(sections[3]["heading_path"], [sections[2]["heading"], label])
            self.assertEqual(sections[5]["heading"], sections[6]["heading"])
            self.assertEqual(len({s["id"] for s in sections}), len(sections))
            for section in sections:
                self.assertEqual(html.count(f'id="{section["anchor"]}"'), 1)
            result = offline.evidence(first[key], sections[3]["id"])
            self.assertEqual(result["excerpt"], sections[3]["text"])
            self.assertEqual(result["citation"]["language"], key[1])
            self.assertEqual(result["citation"]["revision"], "1")
            self.assertEqual(unquote(result["html"]), doc["html"] + "#" + sections[3]["anchor"])
            self.assertNotIn("excerpt", result["citation"])
            self.assertIn("12 V", sections[-1]["text"])
        sections = first[EN][1]["sections"]
        self.assertIn("Prerequisite:", sections[1]["text"])
        self.assertIn("1. Set the base", sections[1]["text"])
        self.assertIn("3. Press the switch", sections[1]["text"])
        self.assertIn("Amber switch", sections[1]["text"])
        self.assertIn("Warning:", sections[4]["text"])
        self.assertIn("Input | 12 V", sections[-1]["text"])
        asset = self.repo.article_path(*EN).parent / "assets" / "switch.svg"
        asset.write_bytes(asset.read_bytes().replace(b"#ffce42", b"#ffdf32"))
        revised = offline.synchronize(self.export("new-image"), self.cache)
        self.assertEqual(first[EN][1]["text"], revised[EN][1]["text"])
        self.assertNotEqual(first[EN][0], revised[EN][0])

    def test_optional_pdf_and_catalog_completeness(self):
        from kbforge.site_release import verify_release_files

        site = self.root / "with-pdf"
        with patch("kbforge.publishing.pdf_available", return_value=True), patch(
            "kbforge.publishing.export_pdf", return_value=b"%PDF-fixture"
        ):
            export_html(self.repo, site, include_api=True)
        verify_release_files(site)
        index = offline.synchronize(site, self.cache)
        result = offline.evidence(index[EN], "flicker")
        self.assertEqual((site / result["pdf"]).read_bytes(), b"%PDF-fixture")
        path = site / "api/v1/catalog.json"
        catalog = json.loads(path.read_bytes())
        catalog["articles"].pop()
        path.write_text(json.dumps(catalog), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Incomplete API catalog"):
            verify_release_files(site)

    def test_intro_and_anchor_collisions(self):
        self.change(EN, "Only introductory prose.")
        self.change(ZH, "说明\n\n## kb-intro\n\n## !!!\n\n## 检查\n\n## 检查")
        site = self.export()
        index = offline.synchronize(site, self.cache)
        self.assertEqual([s["text"] for s in index[EN][1]["sections"]], ["Only introductory prose."])
        for _, doc in index.values():
            html = (site / doc["html"]).read_text(encoding="utf-8")
            ids = [s["anchor"] for s in doc["sections"]]
            self.assertEqual(len(ids), len(set(ids)))
            for anchor in ids:
                self.assertTrue(anchor)
                self.assertEqual(html.count(f'id="{anchor}"'), 1)

    def test_sync_guards_metadata_withdrawal_and_addition(self):
        old = offline.synchronize(self.export(), self.cache)
        prior = self.cache.read_bytes()
        self.change(EN, products=["Lumen 7 Plus"])
        self.change(ZH, status="retired")
        self.change(("LAMP-0003", "en-US"), status="published")
        site = self.export("changed")
        changed = site / "api/v1/articles/LAMP-0003/en-US.json"
        good = changed.read_bytes()
        changed.write_bytes(good + b" ")
        with self.assertRaisesRegex(ValueError, "hash"):
            offline.synchronize(site, self.cache)
        self.assertEqual(prior, self.cache.read_bytes())
        changed.unlink()
        with self.assertRaises(FileNotFoundError):
            offline.synchronize(site, self.cache)
        self.assertEqual(prior, self.cache.read_bytes())
        changed.write_bytes(good)
        read = offline.read
        calls = []

        def interrupt(root, path):
            calls.append(path)
            data = read(root, path)
            return data + b" " if calls.count(path) > 1 else data

        with patch.object(offline, "read", interrupt), self.assertRaisesRegex(ValueError, "changed"):
            offline.synchronize(site, self.cache)
        self.assertEqual(prior, self.cache.read_bytes())
        self.assertNotIn("api/v1/articles/LAMP-0002/en-US.json", calls)
        new = offline.synchronize(site, self.cache)
        self.assertEqual(new[EN][1]["text"], old[EN][1]["text"])
        self.assertNotEqual(new[EN][0], old[EN][0])
        self.assertEqual(new[EN][1]["body_sha256"], old[EN][1]["body_sha256"])
        self.assertNotIn(ZH, new)
        self.assertNotIn(b"zh-CN.json", self.cache.read_bytes())
        self.assertIn(("LAMP-0003", "en-US"), new)

    def test_managed_rollback_reinstates_previous_evidence(self):
        self.repo.config["publication_destinations"] = {"preview": "../published"}

        def publish():
            return publish_site(self.repo, "preview", include_pdfs=False, include_api=True, apply=True)[0]

        def sync():
            folder, _ = load_release(target, active_release(target))
            return offline.synchronize(folder, self.cache)

        target = publish()
        first = sync()
        previous, _ = load_release(target, active_release(target))
        self.change(EN, "## Revised\n\nReplacement evidence.", revision=2)
        publish()
        self.assertNotEqual(sync()[EN][0], first[EN][0])
        current = active_release(target)
        document = previous / "api/v1/articles/LAMP-0001/en-US.json"
        original = document.read_bytes()
        document.write_bytes(original + b" ")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            rollback_site(self.repo, "preview", apply=True)
        self.assertEqual(active_release(target), current)
        document.write_bytes(original)
        rollback_site(self.repo, "preview", apply=True)
        self.assertEqual(sync(), first)

    def test_report_cli_and_workspace(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(app.main([str(self.repo.root), "--knowledge-report"]), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["total_articles"], 4)
        self.assertEqual(report["editions"], dict(published=3, draft=1, retired=1))
        self.assertEqual(report["published_languages"], {"en-US": 2, "zh-CN": 1})
        self.assertEqual(report["published_coverage"]["with_text"], 3)
        self.assertFalse(any(report["advisory"].values()))
        self.change(EN, "![Image 1](assets/switch.svg)\n\n[Broken](#absent)", products=[])
        self.change(ZH, "![Image 1](assets/switch.svg)\n\n[Broken](#absent)")
        self.change(("LAMP-0002", "en-US"), "![](assets/missing.png)\n\n[](../LAMP-9999/en-US.md)")
        report = knowledge_report(self.repo)
        codes = {item["code"] for items in report["advisory"].values() for item in items}
        self.assertTrue({"structure", "short_text", "duplicate", "image", "products", "fragment"} <= codes)
        errors = str(report["validation"]["Error"])
        self.assertIn("missing.png", errors)
        self.assertIn("LAMP-9999", errors)
        self.assertEqual(report["published_coverage"]["without_text"], 1)
        pages = []
        handler = SimpleNamespace(repo=self.repo, page=lambda title, body: pages.append(body))
        app.Handler.validation(handler, {"knowledge": "1"})
        self.assertIn("Knowledge readiness", pages[0])
        self.assertIn("missing.png", pages[0])
