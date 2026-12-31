"""Novel fictional controls where the subject and answer occur in different blocks."""
from pathlib import Path
from unittest import TestCase

from kbforge import chat_feed
from kbforge.repository import Repository
from local_knowledge.reader import read


class Selection:
    """Replay a selection without access to test expectations or document identity."""
    def __init__(self, keys):
        self.keys = keys
        self.calls = 0

    def read(self, data):
        self.calls += 1
        return dict(outcome="answer", claims=[dict(key=k, text=data["evidence"][k]["text"]) for k in self.keys])


class RelevanceTest(TestCase):
    question = "Which models can use this acoustic shroud?"
    applies = "Applies to Petrel N-8."
    excludes = "Does not apply to Petrel N-8A."
    install = "1. Seat the acoustic shroud.\n2. Tighten both clips."
    title = "Acoustic shroud installation"
    products = ("Petrel N-8",)

    def ask(self, body, q=None, *, keys=("s1",), title=None, labels=None, language="en-US"):
        repo = Repository(Path(__file__).parent / "fixtures" / "lumen")
        meta = dict(id="LAMP-0003", language=language, title=title or self.title,
                    products=list(self.products if labels is None else labels),
                    revision=5, status="published", type="article")
        records = [(repo.article_path(meta["id"], language), meta, body, None)]
        doc, = chat_feed.review(repo, language, False, [], structured=True, records=records)
        writer = Selection(keys)
        result = read(writer, [doc], doc, q or self.question, trace=True)
        self.assertEqual(writer.calls, result["retrieval"]["generation_calls"])
        self.assertLessEqual(writer.calls, 1)
        return result

    def withheld(self, result):
        self.assertFalse(result["claims"] or result["sources"], result["answer"])
        self.assertIn(result["classification"], ("ambiguous", "unknown", "incomplete", "conflict"))

    def test_scope_is_distinct_from_operating_instructions(self):
        body = "\n\n".join((self.applies, self.excludes, self.install))
        for selected in [("s1",), ("s2",), ("s1", "s3")]:
            r = self.ask(body, keys=selected)
            self.assertEqual([s["excerpt"] for s in r["sources"]], [self.applies, self.excludes])
            self.assertEqual(r["edition"]["products"], list(self.products))
        for name in ("N-8A", "N-80", "N-8B", "Skua C9"):
            r = self.ask(body, "How do I seat the acoustic shroud on " + name + "?")
            self.withheld(r)
            self.assertEqual(r["retrieval"]["generation_calls"], 0)
        for detail in ("on Petrel N-8", "on Petrel N-8 every 3 minutes, ticket F12", ""):
            r = self.ask(body, "How do I seat the acoustic shroud " + detail + "?")
            self.assertEqual(r["classification"], "procedure")
            self.assertIn("Tighten both clips", r["answer"])
            self.assertIn(self.excludes, r["answer"])
            self.assertIn("Petrel N-8", r["notice"])

    def test_parent_topic_explicit_model_list_and_sibling(self):
        for scope in ("Supported models: Petrel N-8.", "Petrel N-8", self.applies):
            body = ("## Acoustic shroud\n\n### Supported models\n\n" + scope +
                    "\n\n## Spare microphone\n\nPack the microphone only in felt.")
            r = self.ask(body, title="Field kit")
            self.assertEqual([s["excerpt"] for s in r["sources"]], [scope])
            self.assertEqual(r["sources"][0]["heading"], "Acoustic shroud / Supported models")
            self.withheld(self.ask(body, title="Field kit", keys=("s2",)))
            self.withheld(self.ask(body, "Which models can use the acoustic transmitter?", title="Field kit"))

    def test_title_and_mentions_cannot_create_compatibility(self):
        for text in ("Pack the shroud in felt.", "Tested on Petrel N-8.",
                     "Compared with Petrel N-8, the clip is shorter.",
                     "Do not use with Petrel N-8A.", "Warning: N-8A is excluded.",
                     "This device supports a spare microphone on Petrel N-8.",
                     "The trial used an acoustic shroud.", "No products have been tested.",
                     "Does not apply to Petrel N-8.", "Applies to Petrel N-8A.",
                     "Only the auxiliary tray is compatible with Petrel N-8.",
                     "Contact support with your N-8 serial number.", "This may not support Petrel N-8.",
                     "Applies to Kestrel N-8."):
            with self.subTest(text=text):
                self.withheld(self.ask(text))
        for aside in ("Battery charge lasts two weeks.", "Acoustic noise was low."):
            self.withheld(self.ask(self.applies + "\n\n" + aside, keys=("s2",)))
        self.withheld(self.ask("Applies to Petrel N-8A.\n\n" + self.install,
                               "How do I seat the acoustic shroud on N-8?"))
        self.withheld(self.ask("Warning: Does not apply to Petrel N-8A.\n\n" + self.install,
                               "How do I seat the acoustic shroud on N-8A?", labels=()))
        self.withheld(self.ask("Petrel N-8A appears only for comparison.\n\n" + self.install,
                               "How do I seat the acoustic shroud on N-8A?"))

    def test_linked_restrictions_and_unrelated_lists(self):
        restriction = "Never use with Petrel N-8A."
        body = ("## Acoustic shroud\n\n" + self.applies + " See [limits](#limits).\n\n"
                "## Limits\n\n" + restriction)
        r = self.ask(body)
        self.assertEqual([s["heading"] for s in r["sources"]], ["Acoustic shroud", "Limits"])
        self.assertIn(restriction, r["answer"])
        self.withheld(self.ask("## Shipping container\n\n1. Wrap the carton.\n2. Close the box.",
                               "How do I use this acoustic shroud?"))
        r = self.ask("1. Turn the collar.\n2. Tighten the clamp.", "How do I use this acoustic shroud?")
        self.assertEqual(r["classification"], "procedure")
        self.assertIn("2. Tighten the clamp.", r["answer"])

    def test_chinese_heading_and_scope(self):
        body = "## 进气滤网\n\n### 型号\n\n适用于雪雀 J-2。\n\n不适用于雪雀 J-2S。\n\n插入滤网并锁紧。"
        opts = dict(title="维护记录", labels=["雪雀 J-2"], language="zh-CN")
        r = self.ask(body, "进气滤网适用于哪些型号？", **opts)
        self.assertEqual([s["excerpt"] for s in r["sources"]], ["适用于雪雀 J-2。", "不适用于雪雀 J-2S。"])
        self.withheld(self.ask(body, "雪雀 J-2S 如何插入滤网？", **opts))
        self.withheld(self.ask(body.replace("适用于雪雀 J-2。", "已测试雪雀 J-2。"), "进气滤网适用于哪些型号？", **opts))
        self.withheld(self.ask("使用后擦干。", "进气滤网适用于哪些型号？", **opts))

    def test_values_and_functions_need_an_answer_bearing_span(self):
        r = self.ask("## Clock lock\n\nOff.", "What is the clock lock setting?")
        self.assertEqual(r["claims"][0]["text"], "Off.")
        self.withheld(self.ask("## Clock lock\n\nWash the cover.", "What is the clock lock setting?"))
        r = self.ask("## Timing vane\n\nIt directs the pulse train.", "What does the timing vane do?")
        self.assertIn("directs the pulse train", r["answer"])
        self.withheld(self.ask("## Timing vane\n\nIt is black.", "What does the timing vane do?"))
        self.withheld(self.ask("## Timing vane\n\nInstall the bracket.", "What does the timing vane do?"))
        r = self.ask("The timing vane is marked red.", "Which frequency does the timing vane require?")
        self.withheld(r)
        self.assertEqual(r["retrieval"]["relevance_reason"], "insufficient_attribute_support")

    def test_consequential_checks_need_conditional_links_and_human_authority(self):
        checks = "Inspect the gasket for a split.\n\nIf the gasket is intact, obtain a pressure trace."
        control = ("If the pressure trace is flat, forward the trace to an authorized reviewer.\n"
                   "Only an authorized reviewer may approve a repair.")
        q = "Which checks precede repair review?"
        for keys in (("s1",), ("s1","s2"), ("s3",)):
            r = self.ask(checks + "\n\n" + control + "\n\n## Cleaning\n\nWash the crate.", q,
                         title="Bench record", keys=keys)
            self.assertEqual([s["excerpt"] for s in r["sources"]], [*checks.split("\n\n"), control])
            self.assertEqual(r["retrieval"]["verified_claims"], 0)
        for tail in ("", "## Cart repair\n\n" + control, "Only an authorized reviewer may approve a repair.",
                     "If the pressure trace is flat, a repair may be needed.",
                     control.replace("pressure trace", "axle").replace("the trace", "a sample")):
            with self.subTest(tail=tail):
                r = self.ask(checks + "\n\n" + tail, q, keys=("s1","s2"))
                self.withheld(r)
                self.assertEqual(r["retrieval"]["relevance_reason"], "incomplete_dependency")
        self.withheld(self.ask(checks + "\n\n" + control, "Approve this repair."))
        self.withheld(self.ask(checks + "\n\n" + control, "Which checks precede gearbox repair review?"))
        self.withheld(self.ask(checks.split("\n\n")[1] + "\n\n" + control, q))

    def test_scope_honors_conditional_clauses_and_prohibitions(self):
        for condition in ("Only on units fitted with a closed vent.",
                          "Only if firmware 4.0 or later is installed.",
                          "Warning: Never install on Petrel N-8A.", "Petrel N-8A is prohibited."):
            with self.subTest(condition=condition):
                body = "\n\n".join([self.applies, condition, self.install])
                r = self.ask(body)
                self.assertEqual([s["excerpt"] for s in r["sources"]], [self.applies, condition])
                if "N-8A" in condition:
                    self.withheld(self.ask(body, "How do I seat the acoustic shroud on Petrel N-8A?",
                                           labels=["Petrel N-8", "Petrel N-8A"]))

    def test_shared_result_is_not_a_dependency(self):
        for check, condition in (("Inspect the cable for damage.", "If the gearbox shows damage"),
                                 ("Check whether the power lamp is red.", "If the splitter cap is red"),
                                 ("Record the ink test result.", "If the leak test result is unacceptable")):
            body = check + "\n\n" + condition + ", send the scan for repair review by the authorized manager."
            r = self.ask(body, "Which checks precede repair review?")
            self.withheld(r)
            self.assertEqual(r["retrieval"]["relevance_reason"], "incomplete_dependency")

    def test_approval_depends_on_local_explicit_reference(self):
        body = ("## Evidence\n\nInspect the rotor and follow [review](#authority).\n\n"
                "## Authority\n\nIf the rotor is bent, request repair review by the authorized manager.")
        r = self.ask(body, "What checks precede repair review?")
        self.assertEqual([s["heading"] for s in r["sources"]], ["Evidence", "Authority"])
        self.withheld(self.ask(body.replace("#authority", "#gone"), "What checks precede repair review?"))
