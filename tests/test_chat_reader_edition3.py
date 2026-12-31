"""Same rendered inputs and writer across the two experimental readers."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kbforge import chat_feed
from kbforge.repository import Repository
from local_knowledge import reader
from local_knowledge.__main__ import Ollama
from reader_replay import replay
from tools import reader_challenge, reader_trial


class Exact:
    model = "simulated"
    context = 8192
    calls = 0

    def read(self, data):
        self.calls += 1
        self.sent = data["evidence"]
        key = next(iter(self.sent))
        return dict(outcome="answer", claims=[dict(key=key, text=self.sent[key]["text"])])


class EditionTest(unittest.TestCase):
    def ask(self, body, q, *, writer=None, title="Press", section="", version="edition-3", trace=True):
        repo = Repository(Path(__file__).parent / "fixtures" / "lumen")
        meta = dict(id="LAMP-0003", title=title, products=["Tern 47"], language="en-US",
                    revision=2, status="published", type="article")
        record = repo.article_path(meta["id"], "en-US"), meta, body, None
        doc, = chat_feed.review(repo, "en-US", False, [], structured=True, records=[record])
        result = reader.read(writer or Exact(), [doc], doc, q, section=section, trace=trace,
                             reader_version=version)
        m = result["retrieval"]
        self.assertEqual((m["reader_version"], m["prompt_version"], m["schema_version"]),
                         (int(version[-1]), "edition-2", 1))
        self.assertLessEqual(m["generation_calls"], 1)
        for field in ("query_calls", "passage_calls", "summary_calls", "selection_calls", "embedding_requests",
                      "reconciliations", "expansion_calls"):
            self.assertEqual(m[field], 0)
        return result

    def test_real_packet_bound_preserves_all_characters_and_reports_overflow(self):
        provider = Ollama()
        provider.model, provider.context = "simulated", 8192
        body = "## Record mode\n\n" + "\n\n".join(
            f"Record mode card {i} ±°→ [1] " + "界"*32 for i in range(32))
        q = "What is the record mode?"
        baseline = self.ask(body, q, version="edition-2")
        self.assertEqual(baseline["retrieval"]["relevance_reason"], "context_limit")
        for tokens, stop in ((1600, "stop"), (7950, "stop"), (1600, "length")):
            packets = []

            def chat(action, **kwargs):
                self.assertEqual(action, "chat")
                packets.append(kwargs)
                data = json.loads(kwargs["messages"][1]["content"])
                return dict(done=True, done_reason=stop, prompt_eval_count=tokens, eval_count=62,
                            message=dict(content=json.dumps(Exact().read(data))))

            with patch.object(provider, "local"), patch.object(provider, "call", chat):
                result = self.ask(body, q, writer=provider)
            packet, = packets
            m = result["retrieval"]
            self.assertEqual(m["request_bytes"], len(json.dumps(packet, ensure_ascii=False).encode()))
            self.assertGreater(m["full_packet_bytes"], 8500)
            self.assertLessEqual(m["prompt_upper_bound"] + m["output_budget"] + 512, m["context"])
            self.assertEqual(m["budget_method"], "compact_utf8_bound")
            self.assertEqual(packet["format"], reader.SCHEMA)
            self.assertEqual(packet["messages"][0]["content"], reader.SYSTEM)
            delivered = json.loads(packet["messages"][1]["content"])["evidence"]
            self.assertEqual(len(delivered), 32)
            self.assertEqual([s["text"] for s in delivered.values()], body.split("\n\n")[1:])
            if tokens > 7500 or stop == "length":
                self.assertEqual(result["classification"], "invalid_generation")
                self.assertEqual(m["response_issue"], "truncated")
                self.assertFalse(result["sources"])
            else:
                self.assertTrue(result["sources"])
                self.assertEqual(m["omitted"], 0)

    def test_no_slicing_and_private_triggers(self):
        q = "What does the dial do?"
        over = self.ask("## Dial\n\nThe dial controls output. " + "标记±" * 950, q)
        self.assertEqual(over["retrieval"]["generation_calls"], 0)
        self.assertTrue(over["retrieval"]["context_limited"])
        text = "## Dial\n\nThe dial controls output. Continue to Step 9."
        bad = self.ask(text, q)
        self.assertEqual(bad["trace"]["triggers"], ["s1"])
        self.assertEqual(bad["trace"]["omissions"]["s1"], "missing_reference")
        self.assertEqual(bad["retrieval"]["blocking_issues"], 1)
        hidden = self.ask(text, q, trace=False)
        self.assertNotIn("trace", hidden)
        self.assertNotIn("Step 9", json.dumps(hidden["retrieval"]))
        self.assertEqual(self.ask(text, q, section="Absent")["retrieval"]["limitation"], "unknown_section")

    def test_captured_contract_under_new_reader(self):
        rows = replay("edition-3")
        for name in ("R01-B", "R03-nested", "R06-excluded", "R10-C", "R11-emergency", "R18-B",
                     "R24-combination", "R25-handover", "R32-B", "R32-C", "R33-optional"):
            self.assertEqual(rows[name]["retrieval"]["reader_version"], 3)
            self.assertEqual(rows[name]["grade"], "PASS", name)
        for name in ("R01-101D", "R03-D-enveloped", "R32-A"):
            self.assertEqual(rows[name]["classification"], "invalid_generation")
        self.assertFalse(rows["R01-unrelated"]["sources"])

    def test_named_equipment_requires_selection_and_keeps_alternatives(self):
        case = reader_challenge.cases()["K07"]
        with TemporaryDirectory() as temp:
            for version in ("edition-2", "edition-3"):
                send = reader_trial.direct(Path(temp), Exact(), "assist",
                                           corpus="challenge", reader_version=version)
                result = send(reader_trial.inputs(case))
                if version == "edition-2":
                    self.assertFalse(result["sources"])
                    continue
                self.assertEqual(reader_challenge.reader(case, result, "assist", False), ("PASS", []))
                self.assertEqual(result["retrieval"]["coverage"], "qualified")
                self.assertIn("optional alternatives", result["answer"])

    def test_mismatched_title_and_same_paragraph_components(self):
        q = "What does the red lead do?"
        for body in ("## Red lead\n\nThe blue lead carries data.",
                     "The red lead is clipped to the frame. The blue lead carries data."):
            self.assertFalse(self.ask(body, q)["sources"])
        good = "## Red lead\n\nIt carries data."
        self.assertTrue(self.ask(good, q)["sources"])
        bad = self.ask(good, q, title="New wiring in Tern 48")
        self.assertEqual(bad["retrieval"]["preflight"], "metadata_conflict")
        self.assertFalse(bad["sources"])

    def test_sibling_warning_cannot_attach_a_second_method_or_reverse_a_prohibition(self):
        q = "How do I enable direct power?"
        setup = "## Power\n\n1. Enable direct power."
        for extra in ("## Safety\n\nWarning: Never enable direct power.",
                      "## Standby\n\nWarning: Keep away from power.\n\n1. Enable standby."):
            self.assertFalse(self.ask(extra + "\n\n" + setup, q)["sources"])
        body = "## Setup\n\nThe motor must stop before switching.\n\n" + setup
        self.assertIn("must stop", self.ask(body, q, section="Power")["answer"])

    def test_unrelated_title_and_broken_review_link(self):
        title = "Acoustic shroud"
        question = "How do I use the acoustic shroud?"
        wrong = self.ask("## Shipping container\n\n1. Wrap the carton.\n2. Close the box.", question, title=title)
        self.assertFalse(wrong["sources"])
        good = self.ask("1. Turn the collar.\n2. Tighten the clamp.", question, title=title)
        self.assertEqual(good["classification"], "procedure")
        combined = "The wire and cord together transmit power. The green cord is marked with a circle."
        self.assertFalse(self.ask(combined, "What does the green cord do?")["sources"])
        broken = ("## Evidence\n\nInspect the rotor and follow [review](#absent).\n\n"
                  "## Authority\n\nIf the rotor is bent, request repair review by the authorized manager.")
        result = self.ask(broken, "What checks precede repair review?")
        self.assertEqual(result["classification"], "incomplete")
        self.assertEqual(result["retrieval"]["generation_calls"], 0)
        self.assertEqual(result["trace"]["triggers"], ["s1"])

    def test_separate_intact_procedure_can_be_selected_without_splicing(self):
        body = ("## Charging\n\n1. Unplug sensor.\n2. Connect battery to charger.\n\n"
                "## Firmware repair\n\nRemove battery, then reset controller.")
        result = self.ask(body, "How do I connect the battery to the charger?")
        self.assertEqual(result["classification"], "procedure")
        self.assertEqual([s["heading"] for s in result["sources"]], ["Charging", "Charging"])
        self.assertNotIn("reset controller", result["answer"])

    def test_chinese_compound_subject_needs_support_in_actions_too(self):
        title, question = "清点海岸样本", "怎样清点南北两区的样本？"
        good = self.ask("## 分区记录\n\n1. 选择北区。\n2. 选择南区。", question, title=title)
        self.assertEqual(good["classification"], "procedure")
        wrong = self.ask("## 装箱\n\n1. 放入箱中。\n2. 盖上箱盖。", question, title=title)
        self.assertFalse(wrong["sources"])
