"""Exercise every claim with indiscriminate, misleading and malformed planners."""
import json
import unittest

from local_knowledge import Engine
from local_knowledge.synthesis import supported
from test_chat_reliability import SelectAll
from tools.manual_cases import EXPECTED, article, evaluate, manuals, questions


class Writer(SelectAll):
    def generate(self, data):
        keys = list(reversed(data["evidence"]))
        wording = [data["evidence"][k]["excerpt"].replace("Please install", "Install")
                   .replace("Select the internal", "Choose the internal") for k in keys]
        return json.dumps(dict(outcome="answer", claims=keys, wording=wording))


class SynthesisTest(unittest.TestCase):
    def setUp(self):
        self.docs = manuals()
        self.engine = Engine(Writer())

    def ask(self, question, history=(), lang="en-US", scope="review"):
        return self.engine.ask(scope, self.docs, lang, question, history, diagnostics=True)

    def test_mixed_manual_and_removed_sources(self):
        for name, q in questions().items():
            with self.subTest(case=name):
                self.docs = manuals()
                result = self.ask(q)
                self.assertEqual(evaluate(name, result), [], result["answer"])
                self.assertTrue(result["retrieval"]["generation_completed"])
                self.assertTrue(result["retrieval"]["verified_claims"])
                self.assertNotIn("Please install", result["answer"])
                self.docs = [d for d in self.docs if d["id"] != EXPECTED[name][0]]
                self.assertFalse(self.ask(q)["sources"])

    def test_mixed_manual_at_scale(self):
        from tools.technical_cases import collection
        self.docs.extend(doc for doc in collection() if doc["id"].startswith(("PANEL-", "INDEX-")))
        for name, question in questions().items():
            with self.subTest(name=name):
                result = self.ask(question)
                self.assertGreater(result["retrieval"]["passages"], 1650)
                self.assertEqual(evaluate(name, result), [], result["answer"])

    def test_no_conflation_of_models_or_direction(self):
        self.docs = [article("SCREEN", "Wisp A5", ("HDMI input", "Connect the laptop to the HDMI input."),
                             ("Touch", "Connect the USB upstream port for touch control."))]
        answer = self.ask(questions()["T03"])["answer"]
        self.assertIn("HDMI input", answer)
        self.assertIn("USB upstream", answer)
        result = self.ask("How do I connect HDMI and touch on my Wisp A6?")
        self.assertFalse(result["sources"])
        self.assertEqual(result["retrieval"]["abstention"], "unmatched_model")

    def test_polish_and_original_evidence(self):
        result = self.ask(questions()["T07"])
        self.assertIn("Choose the internal", result["answer"])
        self.assertIn("Select the internal", result["sources"][0]["excerpt"])
        self.assertIn("1. Check mute", result["answer"])
        self.assertNotIn("camera", result["sources"][0]["excerpt"])
        self.assertFalse(self.ask(questions()["T04"], scope="published")["sources"])

    def test_different_model_and_followup(self):
        self.docs.append(dict(article("EXTRA", "Oriole D9", ("Wireless screen sharing",
                              "Install the Wing application for wireless sharing.")), products=["Oriole D9"]))
        answer = self.ask("How can I share my screen wirelessly on Oriole D9?")["answer"]
        self.assertIn("Wing", answer)
        self.assertNotIn("CastLeaf", answer)
        self.assertNotIn("Which model", answer)
        answer = self.ask("What about network requirements?", [questions()["T02"]])["answer"]
        self.assertIn("subnet", answer)
        self.assertNotRegex(answer, "factory|browser|Android|Wing")

    def test_explicit_factory_vs_incidental_and_chinese(self):
        answer = self.ask("How do I open the factory menu?")["answer"]
        self.assertIn("service key", answer)
        self.assertNotIn("unplug", answer)
        answer = self.ask("无线投屏有什么网络要求？", lang="zh-CN")["answer"]
        self.assertIn("同一子网", answer)
        self.assertNotIn("工厂", answer)

    def test_conservative_validation(self):
        for original, bad in (("Input | 12 V", "Input is 12 W."),
                              ("Input | 12 V", "Input is 24 V."),
                              ("Only adapter Z7 supports version 2.0.", "Adapter Z8 supports version 2.0."),
                              ("Connect A to B.", "Connect B to A."),
                              ("If dry, connect the probe.", "Connect the probe."),
                              ("It supports pairing.", "It does not support pairing."),
                              ("不支持蓝牙。", "支持蓝牙。"),
                              ("Select the cable.", "Select the cable. [9]")):
            self.assertFalse(supported(bad, original))
        self.assertTrue(supported("Input is 12 V.", "Input | 12 V"))
        self.assertTrue(supported("Use the port to return data.", "The purpose of the port is to return data."))

    def test_fabrication_falls_back_to_cited_span(self):
        self.engine.provider.generate = lambda data: json.dumps(dict(
            outcome="answer", claims=["1"], wording=["No warranty. Reset the unit. [83]"]))
        result = self.ask(questions()["T04"])
        self.assertIn("touch coordinates", result["answer"])
        self.assertNotRegex(result["answer"], "Reset|warranty|83")
        self.assertEqual(result["retrieval"]["rejected"]["unverified_rewrite"], 1)

    def test_wrapping_and_repeated_sibling_procedures(self):
        self.docs = [article("USB", "Manual", ("Touch USB cable",
            "3.\nThe touch USB cable sends touch coordi-\nnates to the laptop.\n"
            "1. Open the administrator menu.\n2. Shut down the unit."))]
        answer = self.ask(questions()["T04"])["answer"]
        self.assertIn("coordinates", answer)
        self.assertNotRegex(answer, "administrator|Shut down|3\\.")

    def test_multiple_inline_pdf_tasks_and_omitted_prerequisite(self):
        self.docs = [article("M", "Portable projector", ("PDF page 4",
                     "System update:\nDo not restart the display during installation.\n"
                     "Wireless screen sharing:\n1. Install the sender app on the computer.\n"
                     "2. Enter the PIN on the display.\n"
                     "Factory menu:\nOpen the service menu and erase settings."))]
        self.engine.provider.generate = lambda data: json.dumps(dict(
            outcome="answer", claims=[list(data["evidence"])[-1]], wording=["Enter the PIN on the display."]))
        answer = self.ask(questions()["T02"])["answer"]
        self.assertIn("1. Install the sender app", answer)
        self.assertIn("2. Enter the PIN", answer)
        self.assertNotRegex(answer, "service|erase|restart")

    def test_network_requirements_do_not_authorize_adjacent_disruption(self):
        self.docs = [article("W", "Projector", ("Wireless sharing / Network requirements",
            "Both devices must use the same subnet. The network settings must be reset to factory defaults. "
            "For wireless sharing, the display must be turned off to enter service mode. "
            "The network must allow automatic power-on. Disconnect the power before configuring the subnet."))]
        result = self.ask(questions()["T05"])
        self.assertIn("same subnet", result["answer"])
        self.assertNotRegex(str(result["sources"]), "factory|service|power|reset")
