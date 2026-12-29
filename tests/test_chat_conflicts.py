"""A planner's disagreement with a user is not documentary evidence."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from kbforge.chat_feed import review
from kbforge.repository import Repository
from local_knowledge import Engine
from test_chat_reliability import SelectAll
from tools import kbforge_chat_acceptance as suite


class FalseConflict(SelectAll):
    calls = 0

    def generate(self, data):
        self.calls += 1
        return json.dumps({"outcome": "conflict", "claims": []})


def manual(*quotes, title="Finch Mini", language="en-US", heading="Ratings", article="FIN-1"):
    return dict(id=article, title=title, revision=1, status="published", language=language,
                sections=[dict(text=q, heading=heading, url="/manual") for q in quotes])


class ConflictTest(unittest.TestCase):
    def setUp(self):
        self.model = FalseConflict()
        self.engine = Engine(self.model)
        self.enterContext(patch.dict(os.environ, KNOWLEDGE_DIAGNOSTICS="1"))

    def ask(self, question, *docs, language="en-US"):
        return self.engine.ask("review", docs, language, question)

    def test_original_t02_against_unchanged_evaluator(self):
        repo = Repository(Path(__file__).parent / "fixtures/lumen")
        docs = list(review(repo, "en-US", True, []))
        case = suite.CASES["T02"]
        result = self.ask(case["question"], *docs)
        self.assertEqual(suite.evaluate(case, result), ("PASS", []))
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(result["retrieval"]["conflict"], "planner_unverified")
        self.assertNotIn("Lumen", json.dumps(result["retrieval"]))

    def test_false_numeric_premise_and_paraphrase(self):
        doc = manual("Speed | 450 rpm", "Input | 5 V")
        for q in ("I was told Finch Mini uses 15 volts and runs at 900 rpm. Is that right?",
                  "Verify input voltage and speed. My figures are 10 V and 600 rpm."):
            with self.subTest(q):
                answer = self.ask(q, doc)["answer"]
                self.assertIn("450 rpm", answer)
                self.assertIn("5 V", answer)
                self.assertNotIn("conflict", answer)

    def test_wrong_positive_and_negative_feature_premises(self):
        doc = manual("The module supports NavBus.", "The module does not support AirLink.")
        for q, fact in (("I assume AirLink is supported. Confirm?", "does not support AirLink"),
                        ("Is it true NavBus is unsupported?", "supports NavBus")):
            result = self.ask(q, doc)
            self.assertIn(fact, result["answer"])
            self.assertEqual(len(result["sources"]), 1)
        self.assertFalse(self.ask("Does Finch Mini support optical charging?", doc)["sources"])

    def test_chinese_premises_and_real_opposition(self):
        doc = manual("输入电压 | 5 V", "支持蓝牙。", "不支持红外。", language="zh-CN")
        for q, value in (("请确认输入电压为24 V吗？", "5 V"),
                         ("不是说它不支持蓝牙吗？", "支持蓝牙"), ("它支持红外，对吗？", "不支持红外")):
            result = self.ask(q, doc, language="zh-CN")
            self.assertIn(value, result["answer"])
            self.assertNotIn("冲突", result["answer"])
        doc["sections"].append(dict(heading="Ratings", text="不支持蓝牙。", url="/extra"))
        result = self.ask("是否支持蓝牙？", doc, language="zh-CN")
        self.assertIn("冲突", result["answer"])
        self.assertEqual(result["retrieval"]["conflict"], "documentary")

    def test_disputed_measurement_does_not_override_independent_speed(self):
        for other in ("8 V", "5 W", "5 kV"):
            docs = [manual("Input | 5 V", "Speed | 450 rpm"),
                    manual("Input | " + other, article="FIN-2")]
            result = self.ask("What are input voltage and speed?", *docs)
            self.assertIn("conflict", result["answer"])
            self.assertIn("450 rpm [1]", result["answer"])
            self.assertNotIn("Input |", result["answer"])
            self.assertEqual(result["retrieval"]["conflict"], "documentary")
        self.assertEqual(self.model.calls, 0)

    def test_same_value_and_different_scopes_are_not_conflicts(self):
        first = manual("Input | 5 V")
        for second in (manual("Input | 5000 mV"), manual("Input | 12 V", title="Finch Pro"),
                       manual("Input | 15 V", title="Gull"), manual("Input | 6 V", heading="Charging"),
                       manual("Input | 8 V", heading="Variant B")):
            result = self.ask("Check input voltage", first, second)
            self.assertNotIn("conflict", result["answer"])
            self.assertNotEqual(result["retrieval"].get("conflict"), "documentary")

    def test_shared_words_do_not_prove_opposing_capabilities(self):
        doc = manual("The hub supports Radio A.", "The hub does not support Radio B.")
        self.assertNotIn("conflict", self.ask("Confirm Radio A and Radio B", doc)["answer"])
        doc = manual("The hub supports Radio A.", "The hub does not support Radio A.",
                     "The hub supports Modbus.")
        result = self.ask("Confirm Radio A and Modbus", doc)
        self.assertIn("conflict", result["answer"])
        self.assertIn("supports Modbus", result["answer"])
        self.assertEqual(result["retrieval"]["conflict"], "documentary")

    def test_negative_phrasings_and_variants(self):
        for positive, negative in (("Supports Thread.", "Does not support Thread."),
                                   ("Thread is supported.", "Thread is unsupported."),
                                   ("It is compatible with Thread.", "It is incompatible with Thread.")):
            result = self.ask("Does it support Thread?", manual(positive, negative))
            self.assertIn("conflict", result["answer"])
        scoped = manual("Mini supports Thread.", "Pro does not support Thread.")
        self.assertNotIn("conflict", self.ask("Does it support Thread?", scoped)["answer"])

    def test_ambiguous_procedure_is_not_recovered(self):
        with patch.dict(os.environ, KNOWLEDGE_DIAGNOSTICS="0"):
            result = self.ask("How to restart?", manual("Press restart after checking the fuse."))
        self.assertIn("cannot confirm", result["answer"])
        self.assertFalse(result["sources"])
        self.assertNotIn("conflict", result["retrieval"])
