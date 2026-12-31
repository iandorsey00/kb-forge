"""Independent paired controls for edition-3 grouping and exact-but-wrong selections."""
from pathlib import Path
from unittest import TestCase

from kbforge import chat_feed
from kbforge.repository import Repository
from local_knowledge.reader import read


class BoundaryTest(TestCase):
    def ask(self, body, question, *, key="s1", section=""):
        repo = Repository(Path(__file__).parent / "fixtures" / "lumen")
        meta = dict(id="LAMP-0003", language="en-US", title="Workshop", products=["Petrel H8"],
                    revision=5, status="published", type="article")
        records = [(repo.article_path(meta["id"], "en-US"), meta, body, None)]
        docs = list(chat_feed.review(repo, "en-US", False, [], structured=True, records=records))

        class Writer:
            calls = 0

            def read(self, data):
                self.calls += 1
                evidence = data["evidence"]
                chosen = key if key in evidence else next(iter(evidence))
                return dict(outcome="answer", claims=[dict(key=chosen, text=evidence[chosen]["text"])])

        writer = Writer()
        result = read(writer, docs, docs[0], question, section=section, reader_version="edition-3")
        stats = result["retrieval"]
        self.assertEqual(stats["reader_version"], 3)
        self.assertEqual(stats["generation_calls"], writer.calls)
        self.assertLessEqual(writer.calls, 1)
        for claim in result["claims"]:
            citation = result["sources"][claim["source"]-1]
            self.assertEqual(citation["excerpt"], claim["text"])
            self.assertEqual(citation["revision"], meta["revision"])
        return result

    def withheld(self, result):
        self.assertIn(result["classification"], ("incomplete", "unknown", "ambiguous", "conflict"), result["answer"])
        self.assertFalse(result["claims"] or result["sources"])

    def test_prerequisite_outside_the_selected_step(self):
        body = ("## Bench setup\n\nBefore opening the clamp, wear protective goggles.\n\n"
                "## Opening the clamp\n\n1. Open the clamp.\n2. Fit the seal.")
        question = "How do I open the clamp?"
        broken = body.replace("wear protective goggles", "follow the [isolation procedure](#isolation)")
        for section in ("", "Opening the clamp"):
            with self.subTest(section=section):
                good = self.ask(body, question, key="s2", section=section)
                self.assertIn("wear protective goggles", good["answer"])
                self.assertIn("Open the clamp", good["answer"])
                self.assertLess(good["answer"].index("wear protective goggles"), good["answer"].index("Open the clamp"))
                self.withheld(self.ask(broken, question, key="s2", section=section))

    def test_last_step_cannot_stand_in_for_the_complete_sequence(self):
        body = ("## Step 1\n\nUnlock the guard.\n\n## Step 2\n\nCheck the indicator.\n\n"
                "## Step 3\n\nStart the motor.")
        question = "How do I start the motor?"
        result = self.ask(body, question, key="s3")
        self.assertEqual([s["heading"] for s in result["sources"]], ["Step 1", "Step 2", "Step 3"])
        self.withheld(self.ask(body.replace("Check the indicator.", "[missing step]"), question, key="s3"))

    def test_named_setup_dependency_needs_its_destination(self):
        setup = "## Setup\n\nBefore powering on, follow the grounding instructions.\n\n"
        ground = "## Grounding\n\nConfirm that the grounding strap is attached.\n\n"
        steps = "## Power on\n\n1. Start the unit.\n2. Close the switch."
        question = "How do I power on?"
        self.withheld(self.ask(setup + steps, question, key="s2"))
        result = self.ask(setup + ground + steps, question, key="s3")
        self.assertIn("grounding strap", result["answer"])
        self.assertIn("Close the switch", result["answer"])

    def test_sibling_procedures_must_not_be_spliced(self):
        question = "How do I join the wireless network?"
        wireless = "Wireless\n\n1. Disconnect the cable.\n2. Join the network."
        wired = "Wired\n\n1. Attach the cable.\n2. Select the wired input."
        body = "## Methods\n\n### " + wireless + "\n\n### " + wired
        good = self.ask(body, question, section="Wireless")
        self.assertIn("Join the network", good["answer"])
        self.assertNotIn("Attach the cable", good["answer"])
        warning = "## " + wireless + "\n\n## " + wired + "\n3. Never enable wireless during this procedure."
        for version in (body, warning):
            with self.subTest(version=version):
                result = self.ask(version, question)
                if result["claims"]:
                    self.assertIn("Join the network", result["answer"])
                    self.assertNotIn("Attach the cable", result["answer"])
                    self.assertNotIn("Select the wired input", result["answer"])
                else:
                    self.withheld(result)

    def test_body_cannot_overrule_product_identity(self):
        question = "What speed should I use on Petrel H8?"
        body = "## Setup\n\nFor Petrel H8 only. Set speed to 5 rpm."
        self.assertIn("5 rpm", self.ask(body, question)["answer"])
        self.withheld(self.ask(body.replace("H8 only", "H8-F only"), question))
        self.withheld(self.ask(body.replace("For Petrel H8 only. Set", "On Petrel H8-F, set"), question))

    def test_function_keeps_conditions_and_distinguishes_components(self):
        question = "What does the red lead do?"
        body = "Only on software version 5.\n\nThe red lead carries touch data."
        answer = self.ask(body, question, key="s2")["answer"]
        self.assertIn("carries touch data", answer)
        self.assertIn("Only on software version 5", answer)
        self.withheld(self.ask("The red lead is clipped to the frame.\n\nThe blue lead carries touch data.",
                              question, key="s2"))

    def test_measurement_symbol_supports_the_property_but_not_other_units(self):
        question = "What voltage should I use for the lamp?"
        self.assertIn("12 V", self.ask("The lamp uses 12 V.", question)["answer"])
        self.withheld(self.ask("The lamp uses 12 A.", question))
