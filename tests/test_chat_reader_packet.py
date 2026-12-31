"""Exercise the pinned reader's actual Ollama packet and untrusted response boundary."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from unittest import TestCase
from unittest.mock import patch

from local_knowledge.__main__ import Ollama
from local_knowledge.reader import read
from test_network import running
from tools.technical_cases import article


TEXT = "The encoder sends timing events to the recorder."
EXACT = dict(key="s1", text=TEXT)
ANSWER = dict(outcome="answer", claims=[EXACT])
# The only prompt delta in the operator's 101E approach B.
CONTRACT = (' Outcome and claims must agree. For a supported factual answer use outcome "answer" and one or more'
            ' claims with exact evidence keys and supported text. For an ordered procedure use outcome "procedure"'
            ' and one applicable key with empty text. Use "unknown", "ambiguous" or "conflict" only with claims: [].'
            ' Never pair a limitation with populated claims.')


def envelope(content, **changes):
    return dict(dict(message=dict(content=content, thinking="hidden-marker"), done=True, done_reason="stop",
                     eval_count=35, prompt_eval_count=234), **changes)


class ReaderPacketTest(TestCase):
    def setUp(self):
        self.provider = Ollama()
        self.provider.model = "qwen3.5:9b"
        self.provider.context = 8192
        span = dict(kind="paragraph", text=TEXT, location="sensor:1", anchor="sensor", path=["Sensor"],
                    anchors=["sensor"], heading="Sensor", issues=[], refs=[], url="/manual/K#sensor")
        self.document = dict(article("K", "Encoder · 编码器", ("Sensor", TEXT)),
                             products=[], spans=[span], url="/manual/K")

    def ask(self, question="What does the encoder do?", **options):
        return read(self.provider, [self.document], self.document, question, **options)

    def submit(self, response, **options):
        with patch.object(self.provider, "call", side_effect=[{}, response]) as calls:
            result = self.ask(**options)
        self.assertEqual([call.args[0] for call in calls.call_args_list], ["show", "chat"])
        return result

    def test_http_bytes_prompt_contract_schema_and_budget(self):
        requests = []

        class LocalDouble(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                response = {} if self.path == "/api/show" else envelope(json.dumps(ANSWER))
                self.wfile.write(json.dumps(response).encode())

        with running(ThreadingHTTPServer(("127.0.0.1", 0), LocalDouble)) as service:
            self.provider.port = service.server_port
            result = self.ask()
        self.assertEqual(result["classification"], "documentary")
        self.assertEqual([path for path, _ in requests], ["/api/show", "/api/chat"])
        raw = requests[1][1]
        body = json.loads(raw)
        self.assertTrue(body["messages"][0]["content"].endswith(CONTRACT))
        self.assertEqual(body["format"]["required"], ["outcome", "claims"])
        self.assertEqual(list(body["format"]["properties"]), ["outcome", "claims"])
        self.assertEqual(body["format"]["properties"]["claims"]["maxItems"], 12)
        self.assertFalse(body["format"]["additionalProperties"])
        self.assertFalse(body["think"])
        self.assertFalse(body["stream"])
        self.assertEqual(body["model"], self.provider.model)
        self.assertEqual(body["options"], dict(num_ctx=8192, num_predict=768, temperature=0))
        self.assertIn("编码器".encode(), raw)
        metrics = result["retrieval"]
        self.assertEqual((result["version"], metrics["reader_version"], metrics["schema_version"]), (1, 2, 1))
        self.assertEqual(metrics["prompt_version"], "edition-2")
        self.assertEqual((metrics["request_bytes"], metrics["packet_bytes"]), (len(raw), len(raw)))
        self.assertEqual((metrics["completion_reason"], metrics["response_completed"]), ("stop", True))
        self.assertEqual((metrics["prompt_eval_count"], metrics["eval_count"]), (234, 35))
        # Fit the old prompt but exceed the new one, including template and output allowances.
        self.provider.context = len(raw) + 512 + 768 - 10
        with patch.object(self.provider, "call") as writer:
            limited = self.ask()["retrieval"]
            writer.assert_not_called()
        self.assertTrue(limited["context_limited"])
        self.assertEqual(limited["packet_bytes"], len(raw))
        self.assertEqual((limited["request_bytes"], limited["generation_calls"]), (0, 0))

    def test_structure_is_distinct_from_invalid_keys_or_outcome_contradiction(self):
        for proposal, issue in (
            (dict(ANSWER, extra=True), "invalid_structure"),
            (dict(ANSWER, outcome="sensitive-marker"), "invalid_structure"),
            (dict(ANSWER, claims=[EXACT] * 13), "invalid_structure"),
            (dict(ANSWER, claims=[]), "empty_claims"),
            (dict(outcome="procedure", claims=[]), "empty_claims"),
            (dict(ANSWER, claims=[dict(text=TEXT)]), "malformed_claim"),
            (dict(ANSWER, claims=[dict(EXACT, url="bad")]), "malformed_claim"),
            (dict(ANSWER, claims=[dict(EXACT, text=42)]), "malformed_claim"),
            (dict(ANSWER, claims=[dict(EXACT, text="")]), "malformed_claim"),
            (dict(ANSWER, claims=[dict(EXACT, key="s99")]), "invalid_reference"),
            (dict(ANSWER, outcome="ambiguous"), "outcome_claim_conflict"),
            (dict(ANSWER, outcome="conflict"), "outcome_claim_conflict"),
        ):
            with self.subTest(proposal=proposal):
                result = self.submit(envelope(json.dumps(proposal)))
                metrics = result["retrieval"]
                self.assertEqual((result["classification"], metrics["response_issue"]), ("invalid_generation", issue))
                self.assertFalse(result["claims"] or result["sources"])
                self.assertTrue(metrics["response_completed"])
                self.assertNotIn("sensitive-marker", json.dumps(result))
                self.assertEqual(metrics["invalid_structure"], int(issue in ("invalid_structure", "malformed_claim")))
                self.assertEqual(metrics["invalid_reference"], int(issue == "invalid_reference"))

    def test_nonrecoverable_envelope_and_identity_errors(self):
        content = json.dumps(ANSWER)
        for response, issue, classification in (
            (TimeoutError(), "provider_failure", "provider_failure"),
            (dict(done=True), "provider_failure", "provider_failure"),
            (envelope(content, model="sensitive-marker"), "model_mismatch", "provider_failure"),
            (envelope(content, done=False), "incomplete_response", "invalid_generation"),
            (envelope(content, done_reason="length"), "truncated", "invalid_generation"),
            (envelope(content, done_reason="sensitive-marker"), "incomplete_response", "invalid_generation"),
        ):
            with self.subTest(issue=issue):
                result = self.submit(response)
                metrics = result["retrieval"]
                self.assertEqual((result["classification"], metrics["response_issue"]), (classification, issue))
                self.assertFalse(metrics["response_completed"] or metrics["generation_completed"])
                self.assertNotIn("sensitive-marker", json.dumps(result))
        with patch.object(self.provider, "call", return_value={"remote_model": "blocked"}) as calls:
            metrics = self.ask()["retrieval"]
        self.assertEqual((calls.call_count, metrics["generation_calls"], metrics["request_bytes"]), (1, 0, 0))

    def test_legitimate_limitations_remain_unanswered(self):
        for outcome in ("unknown", "ambiguous", "conflict"):
            with self.subTest(outcome=outcome):
                result = self.submit(envelope(json.dumps(dict(outcome=outcome, claims=[]))))
                metrics = result["retrieval"]
                self.assertEqual((result["classification"], metrics["returned_outcome"]), (outcome, outcome))
                self.assertFalse(result["claims"] or result["sources"] or metrics["outcome_claim_conflict"])
                self.assertFalse(metrics["rejected"] or metrics["recovered"] or metrics.get("response_issue"))

    def test_procedure_reference_selects_the_sequence_without_a_rewrite(self):
        steps = ["Unplug the encoder.", "Fit the calibration plug.", "Check the lamp."]
        self.document["sections"][0]["text"] = "\n".join(steps)
        span, = self.document["spans"]
        self.document["spans"] = [
            dict(span, kind="item", text=step, location=f"sensor:{i}", lists=[(1, i, True)])
            for i, step in enumerate(steps, 1)]
        proposal = dict(outcome="procedure", claims=[dict(key="s2", text="")])
        result = self.submit(envelope(json.dumps(proposal)), question="Which actions calibrate the encoder?")
        metrics = result["retrieval"]
        self.assertEqual(result["classification"], "procedure")
        self.assertEqual([c["text"] for c in result["claims"]], steps)
        self.assertEqual((metrics["selections"], metrics["populated_claims"], metrics["verified_claims"]), (1, 0, 0))
        self.assertEqual(metrics["restored_steps"], len(steps))

    def test_complete_response_with_unparseable_json(self):
        for text in ("", "{", '{"outcome":"unknown","outcome":"answer","claims":[]}', '"\\ud800"'):
            with self.subTest(text=text):
                result = self.submit(envelope(text), trace=True, capture_proposals=True)
                metrics = result["retrieval"]
                self.assertEqual(result["classification"], "invalid_generation")
                self.assertTrue(metrics["response_completed"])
                self.assertEqual(metrics["response_issue"], "malformed_json" if text else "empty_text")
                self.assertNotIn("proposal", result["trace"])

    def test_capture_requires_both_trace_and_explicit_opt_in(self):
        proposal = dict(ANSWER, claims=[dict(EXACT, text="unsupported-marker")])
        for trace, capture in ((False, False), (False, True), (True, False), (True, True)):
            result = self.submit(envelope(json.dumps(proposal)), trace=trace, capture_proposals=capture)
            self.assertEqual(result["retrieval"]["unsupported_rewrite"], 1)
            self.assertNotIn("hidden-marker", json.dumps(result))
            self.assertNotIn("unsupported-marker", json.dumps(result["retrieval"]))
            if trace and capture:
                self.assertEqual(result["trace"]["proposal"], proposal)
            else:
                self.assertNotIn("unsupported-marker", json.dumps(result))
