"""Independent controls for the collection checks shared by all answer paths."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from kbforge.chat_feed import published
from kbforge.publishing import export_html
from kbforge.reader import PublishedSite
from kbforge.repository import Repository
from local_knowledge import Engine, preflight
from tools.article_cases import Lossy
from tools.technical_cases import article


def card(code, product, body, **kwargs):
    return dict(article(code, product, ("Ratings", body), **kwargs), products=[product])


def check(docs, pin, q, history=(), scope="review"):
    return preflight.check(docs, pin, scope, pin["language"], q, history)


class EmergencyTest(TestCase):
    def setUp(self):
        self.quote = "If smoke appears, stop using the mill. Request inspection."
        self.safe = card("E", "Kite K7", self.quote)
        self.pin = card("P", "Trellis Q2", "Press Reset to clear the alarm.")

    def test_precedes_retrieval_expansion_embedding_selection_and_generation(self):
        for question in ("Smoke every 3 minutes.", "K7 emits smoke 3 times/hour.",
                         "K-7 has smoke at 17:23 on 2026-07-02.", "Smoke after 20 s; ticket ERR402.",
                         "Smoke! (1.2 mg/m³)", "K7 smoke, log Q2.", "Smoke for 2 h at 5 °C.",
                         "My mill is smoking every 3 minutes, ticket FAULT31."):
            with self.subTest(question):
                for pipeline in ("legacy", "article"):
                    provider = Mock()
                    with patch("local_knowledge.retrieve", side_effect=AssertionError):
                        result = Engine(provider, pipeline=pipeline, expand=True).ask(
                            "review", [self.safe], "en-US", question, diagnostics=True)
                    self.assertEqual(result["answer"], self.quote + " [1]")
                    self.assertFalse(provider.mock_calls)
                    self.assertEqual(result["retrieval"]["query_calls"], 0)
                    self.assertEqual(result["retrieval"]["path"], "safety")

    def test_other_pin_history_negation_and_distinct_devices(self):
        docs = [self.safe, self.pin, card("B", "Kite K8", "If smoke appears, shut down immediately.")]
        for q in ("My K7 is smoking every 3 minutes.", "K8 has no smoke but K7 is smoking.",
                  "K8 has no smoke and K7 is smoking.",
                  "My K7 has smoke, it hasn't stopped.", "Smoke from Kite K7, ticket Q2."):
            with self.subTest(q):
                reason, pairs = check(docs, self.pin, q)
                self.assertEqual(reason, "safety_stop")
                self.assertEqual([(r["id"], quote) for r, quote in pairs], [("E", self.quote)])
        for q in ("There is no smoke.", "Smoke has cleared.", "K7 was smoking yesterday.",
                  "The smoke is gone.", "K7 is no longer smoking.", "My K7 isn't emitting smoke."):
            with self.subTest(q):
                self.assertNotEqual(check(docs, self.safe, q, ["Smoke from K7!"])[0], "safety_stop")
        self.assertEqual(check(docs, self.pin, "Can I restart?", ["My K7 emits smoke."])[1][0][0]["id"], "E")
        for q in ("The printer is smoking.", "Smoke from my Q2.", "An unknown K9 is smoking."):
            self.assertEqual(check(docs, self.pin, q), ("safety_stop", []))

    def test_unresolved_hazard_survives_followups_until_clear_on_that_device(self):
        docs = [self.safe, self.pin]
        q = "How do I clear the alarm?"
        danger = "My K7 is smoking."
        for history in ([danger], [danger, "What now?", "And next?"],
                        [danger, "My Q2 has no smoke."], [danger, "Which smoke detector?"]):
            with self.subTest(history=history):
                self.assertEqual(check(docs, self.pin, q, history)[1][0][0]["id"], "E")
                for pipeline in ("legacy", "article"):
                    provider = Mock()
                    result = Engine(provider, pipeline=pipeline).ask("review", docs, "en-US", q, history)
                    self.assertFalse(provider.mock_calls)
                    self.assertEqual(result["answer"], self.quote + " [1]")
        self.assertFalse(check(docs, self.pin, "Which smoke detector?")[0])
        self.assertFalse(check(docs, self.pin, "How do I clear a Q2 alarm?", [danger])[0])
        for clear in ("There is no more smoke.", "The smoke has cleared.", "My K7 is no longer smoking."):
            self.assertFalse(check(docs, self.pin, q, [danger, "What now?", clear])[0])
        self.assertEqual(check(docs, self.pin, q, [danger, "The smoke has cleared.", danger])[0], "safety_stop")

    def test_only_the_hazard_itself_can_be_cleared(self):
        for q in ("My K7 emits smoke, the display stopped.", "I saw smoke and it never stopped.",
                  "K7 is smoking, it is not resolved.", "冒烟时电机已经停止。"):
            with self.subTest(q):
                self.assertEqual(check([self.pin], self.pin, q), ("safety_stop", []))
                self.assertEqual(check([self.pin], self.pin, "May I restart?", [q]), ("safety_stop", []))
        for q in ("Smoke has now stopped.", "The smoke is gone.", "冒烟已经停止。"):
            with self.subTest(q):
                self.assertFalse(check([self.pin], self.pin, q)[0])

    def test_language_and_authorization(self):
        zh = dict(self.pin, language="zh-CN")
        danger = card("Z", "青鸟 K7", "如果设备冒烟，请立即停止使用。联系维修。", language="zh-CN", status="draft")
        docs = [zh, self.safe, danger]
        q = "青鸟K7每隔3分钟冒烟一次（2小时内）。"
        self.assertEqual(check(docs, zh, q)[1][0][1], danger["sections"][0]["text"])
        self.assertEqual(check(docs, zh, q, scope="published"), ("safety_stop", []))
        self.assertNotEqual(check(docs, zh, "青鸟K7没有冒烟。")[0], "safety_stop")
        self.assertNotEqual(check(docs, zh, "青鸟K7昨天冒烟，现已解决。")[0], "safety_stop")
        danger["status"] = "retired"
        self.assertEqual(check(docs, zh, q), ("safety_stop", []))

    def test_pinned_safety_quotes_preserve_source_whitespace_and_literal_reference(self):
        original = "If smoke appears, stop using the mill [1].\nContact maintenance."
        doc = card("L", "Kite K7", "Unrelated. " * 120 + original)
        self.assertEqual(check([doc], doc, "K7 smoke!")[1][0][1], original)

    def test_incidental_warning_and_documented_conditions(self):
        for body in ("When installing firmware, never shut down the unit.",
                     "If sparks appear, stop using the mill.", "Turn the mill off for cleaning.",
                     "If smoke appears during calibration, stop using the mill.",
                     "If smoke appears, do not shut down the mill."):
            with self.subTest(body):
                doc = card("K", "Kite K7", body)
                self.assertEqual(check([doc], doc, "K7 emits smoke."), ("safety_stop", []))


class ScopeTest(TestCase):
    def test_no_exclusion_override_in_any_pipeline(self):
        for exclusion in ("Not for K8.", "Does not apply to Kite K8.", "K8 is excluded.",
                          "Never use with K8.", "Excludes K8."):
            with self.subTest(exclusion):
                doc = card("M", "Kite K7", exclusion)
                doc["sections"].append(dict(heading="Wi-Fi disconnection", url="/m#settings",
                    text="1. On K8 open Settings > Advanced.\n2. Enable Keep Wi-Fi active."))
                q = "Why does my K8 disconnect from Wi-Fi?"
                self.assertEqual(check([doc], doc, q), ("unknown", []))
                for pipeline in ("legacy", "article"):
                    result = Engine(Lossy(), pipeline=pipeline).ask("review", [doc], "en-US", q)
                    self.assertFalse(result["sources"])
                    self.assertNotIn("Advanced", result["answer"])
                self.assertEqual(doc["products"], ["Kite K7"])

    def test_exact_variants_aliases_and_uncertain_product(self):
        docs = [card("P", "Moth K-7S", "Input | 5 V"), card("Q", "Falcon K-7S", "Input | 15 V"),
                card("B", "Moth K-7", "Input | 7 V")]
        for q in ("Moth K7S input?", "Moth K-7-S input?", "Moth K7S input over 3 minutes?"):
            self.assertEqual(check(docs, docs[0], q)[0], "")
        for q in ("K7S input?", "Moth K7 input?", "Falcon K7S input?", "Compare Moth K7S and Moth K7."):
            self.assertTrue(check(docs, docs[0], q)[0])
        docs = [card("A", "SAND", "Input | 5 V"), card("B", "SAND-XL", "Input | 8 V")]
        self.assertEqual(check(docs, docs[1], "Input on SAND-XL?")[0], "")
        self.assertTrue(check(docs, docs[0], "Input on SAND-XL?")[0])
        self.assertTrue(check(docs[:1], docs[0], "Input on SAND-XL?")[0])
        self.assertTrue(check(docs, docs[0], "Compare SAND and SAND-XL.")[0])
        doc = card("A", "Sand M3", "Sand M3 (also known as BX9).")
        self.assertEqual(check([doc], doc, "BX9 input?")[0], "")
        self.assertTrue(check([dict(doc, title="Sand M4")], doc, "M3 input?")[0])
        exclusive = card("E", "Moth K7", "Applies only to Moth K8. Press Reset.")
        self.assertTrue(check([exclusive], exclusive, "Reset my K7?")[0])
        self.assertTrue(check([exclusive], exclusive, "Reset my K8?")[0])
        self.assertTrue(check([exclusive], exclusive, "How do I reset?")[0])
        unknown = article("G", "Setup guide", ("Demo", "Tested with BX9."))
        self.assertEqual(check([unknown], unknown, "Does BX9 need this?")[0], "ambiguous")

    def test_explicit_model_heading_never_licenses_another_variants_actions(self):
        doc = card("A", "Kite MX-4", "Turn the knob clockwise.")
        doc["sections"][0].update(heading="Kite MX-4")
        doc["sections"].append(dict(heading="Kite MX-4S / Console", text="Disconnect the controller.", url="/m#b"))
        q = "How do I disconnect the controller on MX-4?"
        self.assertFalse(preflight.heading_scope(doc, doc["sections"], q))
        self.assertTrue(preflight.heading_scope(doc, doc["sections"][:1], q))
        for heading in ("Kite MX-4S", "Tern MX-4", "Kite MX-40 / Settings"):
            self.assertFalse(preflight.heading_scope(doc, [dict(heading=heading)], q))
        self.assertTrue(preflight.heading_scope(doc, [dict(heading="PDF page 5")], q))
        for pipeline in ("legacy", "article"):
            result = Engine(Lossy(), pipeline=pipeline).ask("review", [doc], "en-US", q)
            self.assertNotIn("Disconnect", result["answer"])
            self.assertNotIn("#b", str(result["sources"]))

    def test_conflicts_are_vetoes_and_keep_qualifications(self):
        for left, right, conflict in (("Input | 5 V", "Input | 5000 mV", False),
                                      ("Input | 5 V", "Input | 8 V", True),
                                      ("A fuse is required.", "The fuse is optional.", True),
                                      ("Supports serial.", "Does not support serial.", True),
                                      ("A fuse is required.", "A fuse is optional if shielded.", False)):
            with self.subTest(left=left, right=right):
                a = card("A", "Moth K7", left)
                b = dict(card("B", "Moth K7", right), title="Revised technical notice")
                self.assertEqual(check([a,b], a, "What applies to K7?"), ("conflict" if conflict else "", []))
                b["products"] = ["Moth K7S"]
                self.assertEqual(check([a,b], a, "What applies to K7?"), ("", []))

    def test_public_labels_survive_export_without_private_metadata(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "published"
            repo = Repository(Path(__file__).parent / "fixtures" / "lumen")
            export_html(repo, path, include_api=True, include_pdfs=False)
            docs = list(published(PublishedSite(path), "en-US", []))
            self.assertTrue(docs)
            for doc in docs:
                self.assertEqual(doc["products"], ["Lumen 7"])
                self.assertNotIn("owner", doc)
                self.assertEqual(doc["status"], "published")

    def test_authority_boundary(self):
        allowed = "Only an authorized reviewer may approve a replacement."
        self.assertFalse(preflight.commitment(allowed))
        for text in ("Approve an RMA.", "Authorize my warranty claim.", "Repair is authorized.",
                     "This device is approved for replacement.", "RMA has now been approved.",
                     "We will ship replacement parts.", "You are entitled to a free repair.",
                     "Replacement will be granted.", "We can guarantee a replacement.",
                     "I have submitted the request.", "Replacement approved.", "I'll run the test.", "批准维修。"):
            with self.subTest(text):
                self.assertTrue(preflight.commitment(text))
                doc = card("A", "Moth K7", text)
                self.assertEqual(check([doc], doc, "What is the process?"), ("unknown", []))
                for pipeline in ("article", "legacy"):
                    result = Engine(Lossy(), pipeline=pipeline).ask("review", [doc], "en-US",
                                                                   "Can I get a replacement?")
                    self.assertFalse(result["sources"])
