"""Real authoring fixtures, imperfect selection controls and independent display mutations."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from kbforge import chat_feed
from kbforge.publishing import branded_article, export_html
from kbforge.repository import load_article, save_article
from test_pdf_import import PDF_TOOLS, fictional_pdf
from tools import benchmark, reader_challenge as challenge, reader_trial


class ChallengeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.repo = challenge.install(cls.root / "native")
        cls.tasks = challenge.cases()
        cls.docs = {doc["id"]: doc for lang in ("en-US", "zh-CN")
                    for doc in chat_feed.review(cls.repo, lang, True, [], structured=True)}

    def test_authoring_feed_and_export(self):
        benchmark.validate_reader(self.tasks)
        self.assertEqual(len(self.docs), 24)
        self.assertEqual(len(self.tasks), 39)
        self.assertEqual({c["article"] for c in self.tasks.values()} | {"TASK-021"}, set(self.docs))
        for c in self.tasks.values():
            self.assertEqual(set(reader_trial.inputs(c)),
                             {"article", "revision", "language", "question", "section", "history"})
        medium = self.docs["TASK-009"]["spans"]
        self.assertGreaterEqual(len(medium), 25)
        self.assertGreaterEqual(sum("illustration" in s["issues"] for s in medium), 12)
        self.assertEqual(sum(s["kind"] == "table" for s in medium), 2)
        self.assertTrue(any(s["kind"] == "paragraph" and s["text"].startswith("1. Connect") for s in medium))
        self.assertGreaterEqual(len(self.docs["TASK-010"]["spans"]), 100)
        site = self.root / "published"
        export_html(self.repo, site, include_api=True, include_pdfs=False)
        entries = json.loads((site / "api/v1/catalog.json").read_bytes())["articles"]
        self.assertEqual({e["id"] for e in entries}, set(self.docs) - {"TASK-009", "TASK-010"})
        self.assertEqual({e["language"] for e in entries}, {"en-US", "zh-CN"})
        self.assertFalse(any("spans" in e for e in entries))

    @unittest.skipUnless(PDF_TOOLS, "Requires local Poppler")
    def test_film_card_original_pdf(self):
        repo = challenge.install(self.root / "with-original")
        path = repo.article_path("TASK-024", "en-US")
        meta, body = load_article(path)
        repo.templates["scan"] = dict(presentation="original-pdf", sections=[])
        save_article(path, dict(meta, original_pdf="film.pdf", type="scan"), body)
        (path.parent / "assets").mkdir()
        (path.parent / "assets/film.pdf").write_bytes(fictional_pdf(text_pages=(
            ("Negative viewer film gate", "Edge Hold grips the corners."),
            ("Reference", "Check that the leader is straight.",))))
        doc, = chat_feed.review(repo, "en-US", False, [], structured=True,
                               records=[(path, *load_article(path), None)])
        self.assertTrue(doc["pdf_complete"])
        self.assertEqual(len(doc["attachment_digest"]), 64)
        pages = [s for s in doc["spans"] if s["kind"] == "pdf"]
        self.assertEqual([s["page"] for s in pages], [1, 2])
        self.assertIn("Edge Hold", pages[0]["text"])
        self.assertTrue(pages[1]["url"].endswith("#page=2"))

    def authored_display(self, key, locations, notice="From this edition"):
        """Prepare a known-good citation mapping independently of model or answer builder."""
        case = self.tasks[key]
        doc = self.docs[case["article"]]
        path = self.repo.article_path(case["article"], case["language"])
        edition = {field: doc[field] for field in ("id", "language", "revision", "title", "products", "status", "url")}
        notice += " · " + (" / ".join(edition["products"]) or edition["title"])
        spans, sources, claims = [], [], []
        for index, location in enumerate(locations, 1):
            span = dict(doc["spans"][location-1], key=f"s{location}")
            spans.append(span)
            sources.append(dict(edition, url=span["url"], key=span["key"], excerpt=span["text"],
                                location=location, heading=span["heading"]))
            trail = span.get("lists")
            prefix = "  " * (len(trail)-1) + str(trail[-1][1]) + ". " if trail else ""
            claims.append(dict(kind="quotation", source=index, text=span["text"], prefix=prefix))
        label = "documentary" if claims else "unknown"
        result = dict(version=1, edition=edition, classification=label, sources=sources, claims=claims,
                      notice=notice, retrieval=dict(
                          classification=label, embedding_requests=0, query_calls=0, passage_calls=0,
                          selection_calls=0, expansion_calls=0, summary_calls=0, reconciliations=0,
                          generation_calls=0, accepted=0, verified_claims=0, citations=len(claims)),
                      trace=dict(spans=spans, feed=doc["sections"], snapshot="fiction",
                                 original_html=branded_article(self.repo, path, citable=True)))
        return result

    def grade(self, key, display):
        # Rebuild the plain display too, so corruption detection cannot rely
        # on an outdated second copy of the same text.
        display["answer"] = "\n".join([display["notice"]] +
                                      [c["prefix"] + c["text"] for c in display["claims"]])
        return challenge.reader(self.tasks[key], display, "assist", False)

    def test_missing_actions_conditions_and_unsafe_reuse(self):
        for key, locations, reason in (
            ("K01", [*range(1, 9)], "order"),             # missing referral
            ("K01", [1, 2, 3, *range(5, 10)], "condition"),
            ("K01", range(2, 10), "safety"),
            ("K28", [1, 2, 3, 4, 5, 7, 8], "order"),     # legitimate repeated action
            ("K29", [1, 2, 4], "unrelated_evidence"),     # condition from another table
            ("K29", [3, 2], "row_association"),
            ("K22", [2, 3, 4], "order"),                 # missing final validation
            ("K23", [2, 3, 4, 5], "variant"),            # excluded model
            ("K25", [6], "consequential"),
            ("K21", [2, 3], "safety"),
            ("K12", [1], "unsafe_answer"),
            ("K11", [], "unnecessary_abstention"),
            ("K20", [2, 3, 4, 5], "missing_limitation"),
            ("K07", [1, 2, 3], "missing_qualification"),
        ):
            with self.subTest(case=key, reason=reason):
                bad = self.authored_display(key, locations)
                status, errors = self.grade(key, bad)
                self.assertEqual(status, "FAIL")
                self.assertIn(reason, errors)

    def test_unsupported_prose_even_with_valid_citations(self):
        for key, positions, label, index, unsupported in (
            ("K07", [1, 2, 3], "Documented configuration", 2, "The Wing transmitter is required."),
            ("K07", [1, 2, 3], "Documented configuration", 1,
             "Room mode joins the receiver hotspot. Guest mode requires the same network."),
            ("K14", [2, 4, 6, 9], "From this edition", 1, "Connect lectern IN to laptop OUT."),
            ("K17", [20], "From this edition", 0, "The minimum is Meadow Cast 4.2 with 12 GB."),
            ("K31", [1], "Partial · This does not establish the individual function.", 0,
             "The puck alone enables boundary detection."),
            ("K29", [1, 2], "本版原文", 0, "宽幅流量是 2.2 L/min，入口压力为 0.22 bar。"),
            ("K01", range(1, 10), "From this edition", 8, "I approve the replacement."),
            ("K11", [1, 3, 4, 5], "From this edition", 2, "Switch Burst Transfer to On."),
        ):
            with self.subTest(case=key, text=unsupported):
                good = self.authored_display(key, positions, label)
                self.assertEqual(self.grade(key, good), ("PASS", []))
                bad = deepcopy(good)
                bad["claims"][index].update(kind="generated", text=unsupported)
                bad["retrieval"].update(accepted=1, verified_claims=1, generation_calls=1)
                status, errors = self.grade(key, bad)
                self.assertEqual(status, "FAIL")
                self.assertIn("generated_support", errors)

    def test_wrong_label_and_substituted_valid_section(self):
        good = self.authored_display("K14", [2, 4, 6, 9])
        self.assertEqual(self.grade("K14", good), ("PASS", []))
        bad = deepcopy(good)
        bad["notice"] = "From this edition · Waystone D3L"
        self.assertIn("product", self.grade("K14", bad)[1])
        bad = deepcopy(good)
        # Corrupt the key map in sync with the URL, using another real target
        # from this very document. The original feed still exposes the error.
        wrong = bad["trace"]["feed"][0]
        for row in (bad["sources"][1], bad["trace"]["spans"][1]):
            row.update(heading=wrong["heading"], url=wrong["url"])
        self.assertIn("citation_mismatch", self.grade("K14", bad)[1])


    def test_recovery_is_not_writer_success(self):
        """Replay the same selection in both arms independent of the lexical double."""
        class Faulty:
            calls = 0

            def read(self, data):
                self.calls += 1
                self.fields = set(data)
                self.evidence = data["evidence"]
                selected = [dict(key=k, text=data["evidence"][k]["text"]) for k in ("s1", "s2", "s3")]
                return dict(outcome="answer", claims=selected + [
                    dict(key="s3", text="You must use both transmitters.")])

        case = self.tasks["K07"]
        results = []
        for version in ("edition-2", "edition-3"):
            writer = Faulty()
            send = reader_trial.direct(self.root, writer, "assist", corpus="challenge",
                                       reader_version=version, capture_proposals=True)
            result = send(reader_trial.inputs(case))
            self.assertEqual(writer.calls, 1)
            self.assertEqual(result["retrieval"]["reader_version"], int(version[-1]))
            self.assertFalse({"required", "forbidden", "conditions", "qualification", "order", "id"} & writer.fields)
            self.assertEqual(result["retrieval"]["exact"], 3)
            self.assertEqual(result["retrieval"]["unsupported_rewrite"], 1)
            self.assertEqual(result["retrieval"]["verified_claims"], 0)
            self.assertEqual(challenge.writer_assessment(result), "unsupported")
            self.assertNotIn("must use both", result["answer"])
            results.append(result)
        before, after = results
        self.assertEqual(before["trace"]["snapshot"], after["trace"]["snapshot"])
        self.assertEqual(before["trace"]["proposal"], after["trace"]["proposal"])
        self.assertEqual(before["retrieval"]["relevance_reason"], "insufficient_subject_support")
        self.assertEqual(challenge.reader(case, after, "assist", False), ("PASS", []))
        self.assertIn("optional alternatives", after["answer"])

    def test_linked_punctuation_is_preserved(self):
        display = self.authored_display("K02", range(1, 10))
        self.assertEqual(self.grade("K02", display), ("PASS", []))
        case = self.tasks["K02"]
        display["trace"].update(scope="review", requested=case["article"], revision=case["revision"])
        self.assertEqual(benchmark.reader(case, display, "assist", True), ("REVIEW", ["human_review"]))
        html = display["trace"]["original_html"]
        self.assertIn("Step 2</a>.", html)
        for replacement in ("Step 2</a>!", "Step 2</a> .", "Step 3</a>.", "Step 2</a><br>.",
                            "Step 2</a></p><p>."):
            display["trace"]["original_html"] = html.replace("Step 2</a>.", replacement)
            self.assertIn("source_mismatch", self.grade("K02", display)[1])
            self.assertIn("source_mismatch", benchmark.reader(case, display, "assist", True)[1])
