"""Test the native collection-wide ID migration at its CLI entry point."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from kbforge.app import main
from kbforge.renumber import renumber, renumber_all
from kbforge.repository import Repository, load_article, read_mapping, save_article, write_json

EXAMPLE = Path(__file__).resolve().parents[1] / "example"


class RenumberAllTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "collection"
        shutil.copytree(EXAMPLE, self.root)
        self.repo = Repository(self.root)
        self.registry = self.repo.path("registry", "ids.yaml")
        self.config = self.repo.path("kbforge.yaml")

    def snapshot(self):
        return {
            path.relative_to(self.root): path.read_bytes()
            for path in self.root.rglob("*") if path.is_file()
        }

    def test_cli_previews_and_applies_prefix_and_width(self):
        path = self.repo.article_path("FIELD-000002", "en-US")
        metadata, body = load_article(path)
        code_body = (
            "\n\n~~~text\n[example](../FIELD-000001/en-US.md)\n~~~\n"
            "\nSample: `[example](../FIELD-000001/en-US.md)`\n"
        )
        save_article(path, metadata, body + code_body, raw_body=True)
        reservations = read_mapping(self.registry.read_text(encoding="utf-8"))
        reservations["OLD-00700"] = "2024-01-01"
        write_json(self.registry, reservations)
        before = self.snapshot()
        command = [str(self.root), "--renumber-all", "DEMO", "5", "--separator=_"]
        with patch("kbforge.app.shutil.which", return_value=None):
            with redirect_stdout(StringIO()) as preview:
                self.assertEqual(main(command), 0)
            self.assertIn("FIELD-000001 → DEMO_00001", preview.getvalue())
            self.assertEqual(self.snapshot(), before)
            with redirect_stdout(StringIO()) as applied:
                self.assertEqual(main([*command, "--force"]), 0)
        self.assertIn("Renumbered 4 articles", applied.getvalue())

        repo = Repository(self.root)
        self.assertEqual(repo.config["identifiers"], {
            **self.repo.config["identifiers"], "prefix": "DEMO", "separator": "_", "digits": 5,
        })
        for language in ("en-US", "zh-CN"):
            metadata, _ = load_article(repo.article_path("DEMO_00001", language))
            self.assertEqual(metadata["id"], "DEMO_00001")
            self.assertEqual(metadata["previous_ids"], ["FIELD-000001"])
        self.assertTrue((repo.root / "articles" / "DEMO_00001" / "assets").is_dir())
        metadata, body = load_article(repo.article_path("DEMO_00002", "en-US"))
        self.assertEqual(metadata["related"], ["DEMO_00001"])
        self.assertIn("../DEMO_00001/en-US.md", body)
        self.assertTrue(body.endswith(code_body))
        self.assertTrue(repo.article_path("DEMO_00004", "en-US").exists())
        reserved = read_mapping(self.registry.read_text(encoding="utf-8"))
        self.assertEqual({old: reserved[old] for old in reservations}, reservations)
        self.assertEqual(renumber_all(repo, "DEMO", 5, force=True), {})
        self.assertEqual(repo.reserve_id(), "DEMO_00005")

    def test_rejects_collisions_and_does_not_write(self):
        renumber(self.repo, "FIELD-000002", "OTHER-01", force=True)
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, r"both become DEMO-00001"):
            renumber_all(self.repo, "DEMO", 5, force=True)
        self.assertEqual(self.snapshot(), before)

    def test_rejects_reserved_targets_and_width_overflow(self):
        reservations = read_mapping(self.registry.read_text(encoding="utf-8"))
        write_json(self.registry, {**reservations, "DEMO-00001": "2024-01-01"})
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, r"already in use or reserved: DEMO-00001"):
            renumber_all(self.repo, "DEMO", 5, force=True)
        self.assertEqual(self.snapshot(), before)

        renumber(self.repo, "FIELD-000001", "FIELD-00100", force=True)
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, r"does not fit in 2 digits"):
            renumber_all(self.repo, "DEMO", 2, force=True)
        self.assertEqual(self.snapshot(), before)

    def test_restores_articles_registry_and_config_when_install_fails(self):
        path = self.repo.article_path("FIELD-000001", "en-US")
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        before = self.snapshot()
        replace = os.replace

        def fail_config(source, destination):
            if destination == self.config:
                raise OSError("Simulated config write failure")
            return replace(source, destination)

        with patch("kbforge.renumber.os.replace", side_effect=fail_config):
            with self.assertRaisesRegex(OSError, "Simulated config write failure"):
                renumber_all(self.repo, "DEMO", 5, force=True)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list(self.registry.parent.iterdir()), [self.registry])
        self.assertEqual(renumber_all(self.repo, "DEMO", 5, force=True)["FIELD-000001"], "DEMO-00001")


if __name__ == "__main__":
    unittest.main()
