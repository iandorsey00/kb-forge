"""Exercise edition-3 references through actual workspace Markdown and PDF extraction."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from kbforge import chat_feed
from kbforge.repository import Repository, load_article, save_article
from local_knowledge.reader import damage
from local_knowledge.references import inspect_spans
from test_pdf_import import PDF_TOOLS, fictional_pdf
from tools import reader_cases


def outline(body):
    repo = Repository(Path(__file__).parent / "fixtures" / "lumen")
    meta = dict(id="LAMP-0003", language="en-US", title="Tailstock", products=["Yew V3"],
                revision=5, status="published", type="article")
    records = [(repo.article_path(meta["id"], "en-US"), meta, body, None)]
    doc, = chat_feed.review(repo, "en-US", False, [], structured=True, records=records)
    return [dict(s, key=f"s{i}") for i, s in enumerate(doc["spans"], 1)]


class ReferenceTest(unittest.TestCase):
    def test_branch_and_named_reference_closure(self):
        original = outline("""## Carriage

### Step 1

If seated, go to Step 3 or otherwise proceed to Step 2.

### Step 2 — approach

Use the lever. Continue to Step 3.

### Step 3

Refer to the following section.

## Press test

Press down. Proceed to Resolution.

## Resolution

Close the slot and check the mark.""")
        self.assertIn("damaged", damage(original))  # reproduce the unchanged edition-2 decision
        snapshot = deepcopy(original)
        spans, issues = inspect_spans(original)
        self.assertEqual(original, snapshot)
        self.assertEqual([s["refs"] for s in spans],
                         [[spans[2]["anchor"], spans[1]["anchor"]], [spans[2]["anchor"]],
                          ["press-test"], ["resolution"], []])
        self.assertEqual([i["severity"] for i in issues], ["note"] * 5)
        self.assertEqual([s["url"] for s in spans], [s["url"] for s in original])

    def test_repeated_sections_and_broken_targets(self):
        body = """## Crank

### Step 1

Continue to Step 2.

### Step 2

A.

## Lever

### Step 1

Continue to Step 2.

### Step 2

B."""
        spans, issues = inspect_spans(outline(body))
        self.assertEqual([s["refs"] for s in spans], [[spans[1]["anchor"]], [], [spans[3]["anchor"]], []])
        self.assertEqual(len(issues), 2)
        for variant, reason in (
            (body.replace("### Step 2\n\nA.", ""), "missing_reference"),
            (body.replace("A.", "A.\n\n### Step 2\n\nDifferent."), "ambiguous_reference"),
            (body.replace("A.", "![Original figure 1](assets/a.png)"), "missing_reference"),
        ):
            with self.subTest(variant=variant):
                _, issues = inspect_spans(outline(variant))
                self.assertIn(dict(key="s1", reason=reason, severity="blocking"), issues)

    def test_normalized_local_anchors_and_safety(self):
        body = """Follow the [interlock checks](#Interlock%20Test) before opening.

## Interlock test

1. Press Test.
2. Verify the lock stays closed."""
        original = outline(body)
        self.assertIn("unresolved", damage(original))
        spans, issues = inspect_spans(original)
        self.assertEqual(spans[0]["refs"], ["interlock-test"])
        self.assertEqual(spans[0]["source_refs"], ["Interlock Test"])
        self.assertEqual(issues, [dict(key="s1", reason="resolved_reference", severity="note",
                                      target="interlock-test")])
        for instruction in ("Refer to the safety section.", "See the approval page for checks.",
                            "Proceed to Resolution.", "Continue to Step 4.", "See “Press test”.",
                            "Follow the [checks](#interlock-test-2)."):
            with self.subTest(instruction=instruction):
                _, issues = inspect_spans(outline(instruction + "\n\n## Interlock test\n\nTest."))
                self.assertEqual(issues, [dict(key="s1", reason="missing_reference", severity="blocking")])

    def test_same_list_and_chinese_references(self):
        spans, issues = inspect_spans(outline("1. Continue to Step 2.\n2. Turn left."))
        self.assertEqual(issues[0]["severity"], "note")
        self.assertEqual(spans[0]["refs"], [])  # not a second procedure
        _, issues = inspect_spans(outline("1. Continue to Step 3.\n2. Turn left."))
        self.assertEqual(issues[0]["severity"], "blocking")
        spans, issues = inspect_spans(outline("## 第1步\n\n转至第2步。\n\n## 第2步\n\n参见《验证》。\n\n## 验证\n\n检查指针。"))
        self.assertEqual(spans[0]["refs"], ["第2步"])
        self.assertEqual(spans[1]["refs"], ["验证"])
        self.assertEqual(len(issues), 2)

    def test_follow_a_named_procedure(self):
        for text, title in (("Follow the seal procedure.", "Seal"),
                            ("Follow the seal procedure before opening.", "Seal procedure"),
                            ("Refer to the seal procedure.", "Seal"),
                            ("Before opening, see the grounding instructions.", "Grounding"),
                            ("Lock the cover per the seal instructions.", "Seal"),
                            ("按照校准步骤操作。", "校准")):
            with self.subTest(text=text):
                spans, issues = inspect_spans(outline(text + "\n\n## " + title + "\n\nReady."))
                self.assertEqual(spans[0]["refs"], [spans[1]["anchor"]])
                self.assertEqual([i["severity"] for i in issues], ["note"])
                _, issues = inspect_spans(outline(text + "\n\n## Inventory\n\nReady."))
                self.assertEqual([i["reason"] for i in issues], ["missing_reference"])

    def test_missing_visible_ordinals_and_legitimate_restarts(self):
        for body in ("## Step 2\n\nStart motor.",
                     "## Step 1\n\nArm.\n\n## Step 2\n\n## Step 3\n\nStart motor.",
                     "## 第一步\n\n准备。\n\n## 第三步\n\n启动。",
                     "1. Arm.\n\nOriginal figure 2\n\n3. Start motor.",
                     "1\\. Arm.\n\n3\\. Start motor."):
            with self.subTest(body=body):
                spans, issues = inspect_spans(outline(body))
                self.assertIn(dict(key=spans[-1]["key"], reason="missing_step", severity="blocking"), issues)
        for body in ("1. Arm.\n\nOriginal figure 2\n\n2. Start motor.",
                     "1. Stop.\n\nWait.\n\n1. Start motor.",
                     "1. Arm.\n    1. Check seal.\n    2. Check lamp.\n2. Start motor.",
                     "1\\. Arm.\n\n2\\. Start motor.\n\n3.9 volts."):
            with self.subTest(body=body):
                self.assertFalse([i for i in inspect_spans(outline(body))[1] if i["severity"] == "blocking"])

    def test_decoration_and_genuine_missing_information(self):
        spans, issues = inspect_spans(outline("""![](assets/bracket.png)

Original figure 3

[Optional download](#retired)

[Optional gallery](https://example.invalid/gallery)

## Safety

Set the jumper as shown in Figure 6.

1. [Verify limits](https://example.invalid/limits).

## History

[missing page 7]"""))
        self.assertEqual(len(spans), 7)
        self.assertEqual([(r["key"], r["reason"], r["severity"]) for r in issues], [
            ("s1", "decorative_figure", "omit"), ("s2", "decorative_figure", "omit"),
            ("s3", "optional_download", "omit"), ("s4", "optional_reference", "omit"),
            ("s5", "missing_illustration", "blocking"), ("s6", "external_reference", "blocking"),
            ("s7", "damaged", "blocking")])
        for text in ("1. ![](assets/diagram.png)", "Download using the link below.", "Refer to Figure 4.",
                     "Optional [switch](https://example.invalid) only if locked.",
                     "Optional [diagram](https://example.invalid). Never open the lid."):
            self.assertEqual(inspect_spans(outline(text))[1][0]["severity"], "blocking")

    def test_layout_damage_is_a_blocker_even_with_empty_text(self):
        span, = outline("| A | B |\n| --- | --- |\n| Signal | |")
        self.assertIn("uncertain_cells", span["issues"])
        _, issues = inspect_spans([dict(span, text="")])
        self.assertEqual([i["severity"] for i in issues], ["blocking"])
        for text in ("Page 1 of 3\n\nPage 3 of 3", "Page 2 of 3"):
            self.assertEqual(inspect_spans(outline(text))[1][0]["reason"], "page_gap")

    def test_installed_condition_requires_specific_following_action(self):
        prefix = "Install the bench viewer using the link below.\n\n## Operation\n\n"
        self.assertEqual(inspect_spans(outline(prefix+"1. Launch Bench Viewer."))[1], [
            dict(key="s1", reason="requires_installed", severity="omit")])
        for other in ("1. Launch Bench Driver.", "1. Remove the lock.", ""):
            self.assertEqual(inspect_spans(outline(prefix+other))[1][0]["severity"], "blocking")

    @unittest.skipUnless(PDF_TOOLS, "Requires local PDF tools")
    def test_attachment_page_identity_and_quality(self):
        with TemporaryDirectory() as folder:
            repo = reader_cases.install(Path(folder)/"press")
            path = repo.article_path("FIELD-001", "en-US")
            meta, _ = load_article(path)
            repo.templates["original"] = dict(presentation="original-pdf", sections=[])
            save_article(path, dict(meta, original_pdf="plate.pdf", type="original"), "Plate inspection.")
            (path.parent/"assets").mkdir()
            (path.parent/"assets/plate.pdf").write_bytes(fictional_pdf(text_pages=(
                ("Inspect the joint for cracks.", "See page 2."), ("Verify the seal is seated.",))))
            doc = next(chat_feed.review(repo, "en-US", True, [], structured="FIELD-001"))
            pages = [dict(s, key=f"p{s['page']}") for s in doc["spans"] if s["kind"] == "pdf"]
            spans, issues = inspect_spans(pages)
            self.assertEqual(spans[0]["refs"], [pages[1]["anchor"]])
            self.assertEqual(issues[0]["severity"], "note")
            self.assertTrue(spans[1]["url"].endswith("#page=2"))
            _, issues = inspect_spans([dict(pages[1], issues=["ocr"])])
            self.assertEqual({i["reason"] for i in issues if i["severity"] == "blocking"}, {"ocr", "page_gap"})
