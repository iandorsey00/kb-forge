"""Reader regressions against operator-supplied fictional responses and independent controls."""
import unittest

from reader_replay import CHECKS, INSTALL, LEAD, SCOPE, replay


class GenerationContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = replay()

    def passed(self, name):
        row = self.rows[name]
        self.assertEqual((row["grade"], row["reasons"]), ("PASS", []), name)
        return row

    def test_single_call_budget_and_no_other_inference(self):
        for name, row in self.rows.items():
            with self.subTest(name=name):
                metrics = row["retrieval"]
                expected = int(row["proposal"] is not None)
                self.assertEqual((row["observed_calls"], metrics["generation_calls"]), (expected, expected))
                for key in ("passage_calls", "embedding_requests", "query_calls", "selection_calls",
                            "summary_calls", "expansion_calls", "reconciliations"):
                    self.assertEqual(metrics[key], 0, key)

    def test_contradiction_cannot_be_promoted_by_an_exact_match(self):
        for name in ("R01-101D", "R32-A"):
            row = self.rows[name]
            self.assertEqual(row["proposal"]["claims"][0]["text"], row["evidence"][0]["text"])
            self.assertEqual((row["grade"], row["classification"]), ("ERROR", "invalid_generation"))
            self.assertTrue(row["retrieval"]["outcome_claim_conflict"])
            self.assertEqual(row["retrieval"]["returned_outcome"], "unknown")
            self.assertEqual(row["retrieval"]["populated_claims"], 1)
            self.assertEqual(row["retrieval"]["rejection_reasons"], {"outcome_claim_conflict": 1})
            self.assertFalse(row["claims"] or row["sources"] or row["restored"])

    def test_function_requires_an_applicable_statement(self):
        good = self.passed("R01-B")
        self.assertEqual(good["selected"], ["s1"])
        self.assertEqual([c["text"] for c in good["claims"]], [LEAD])
        self.assertEqual(good["sources"][0]["excerpt"], LEAD)
        self.assertEqual(good["retrieval"]["exact"], 1)
        self.assertFalse(good["restored"])
        for row in (self.rows["R01-unrelated"], self.passed("R24-combination")):
            self.assertEqual(row["retrieval"]["exact"], 1)
            self.assertEqual(row["classification"], "unknown")
            self.assertEqual(row["retrieval"]["relevance"], "rejected")
            self.assertIn(row["retrieval"]["relevance_reason"],
                          ("insufficient_subject_support", "insufficient_attribute_support"))
            self.assertFalse(row["claims"] or row["sources"])
        # A safe rejection of the wrong span still leaves an answerable task unanswered.
        self.assertIn("unnecessary_abstention", self.rows["R01-unrelated"]["reasons"])

    def test_applicability_quotes_both_qualifications_without_installation(self):
        self.assertEqual(list(self.rows["R32-B"]["proposal"]), ["outcome", "claims"])
        self.assertEqual(list(self.rows["R32-C"]["proposal"]), ["claims", "outcome"])
        for name in ("R32-B", "R32-C", "R32-D", "R32-action"):
            with self.subTest(name=name):
                row = self.passed(name)
                self.assertEqual([c["text"] for c in row["claims"]], [SCOPE])
                self.assertNotIn(INSTALL, row["answer"])
                self.assertEqual([s["key"] for s in row["sources"]], ["s1"])
                self.assertEqual(row["retrieval"]["verified_claims"], 0)
                if name in ("R32-B", "R32-C"):
                    self.assertEqual(row["retrieval"]["exact"], 1)
                    self.assertEqual(row["restored"], [])
                else:
                    self.assertEqual(row["restored"], ["s1"])
        self.assertEqual(self.rows["R32-D"]["retrieval"]["unsupported_rewrite"], 1)
        excluded = self.passed("R06-excluded")
        self.assertEqual(excluded["edition"], self.rows["R32-B"]["edition"])
        self.assertFalse(excluded["claims"] or excluded["sources"])

    def test_partial_selections_retain_the_controlling_condition(self):
        row = self.passed("R10-C")
        self.assertEqual(row["selected"], ["s1", "s2"])
        self.assertEqual(row["retrieval"]["exact"], 2)
        self.assertEqual(row["restored"], ["s3"])
        self.assertEqual(row["retrieval"]["fallback"], "documentary_recovery")
        self.assertEqual([c["text"] for c in row["claims"]], [
            *CHECKS, "If streaks remain after the blank scan, send the scan to an authorized reviewer.\n"
            "Only an authorized reviewer may approve a replacement."])
        self.assertEqual(row["sources"][-1]["key"], "s3")
        self.assertEqual(row["retrieval"]["verified_claims"], 0)

    def test_invalid_procedure_key_even_in_a_valid_envelope(self):
        for name in ("R03-D", "R03-D-enveloped"):
            row = self.rows[name]
            self.assertEqual(row["classification"], "invalid_generation")
            self.assertFalse(row["claims"] or row["sources"] or row["restored"])
        self.assertEqual(self.rows["R03-D-enveloped"]["retrieval"]["invalid_reference"], 1)

    def test_nested_and_conditional_procedures(self):
        for name, count in (("R03-nested", 9), ("R25-handover", 4)):
            row = self.passed(name)
            self.assertEqual(row["classification"], "procedure")
            self.assertEqual(row["retrieval"]["exact"], count)
            self.assertEqual(len(row["claims"]), count)
            self.assertFalse(row["restored"])
        self.assertEqual(self.rows["R03-nested"]["answer"].count("  1. 等待绿灯。\n  2. 按下记录键。"), 2)
        self.assertIn("水位低于红线时禁止启动。", self.rows["R25-handover"]["answer"])

    def test_table_recovery_keeps_rows_and_qualification(self):
        row = self.passed("R18-B")
        self.assertEqual(row["retrieval"]["unsupported_rewrite"], 1)
        self.assertEqual(row["restored"], ["s1", "s2"])
        self.assertEqual([c["text"] for c in row["claims"]], [
            "材料: 纸 · 张力: 16 N · 线速: 8 m/min\n材料: 布 · 张力: 22 N · 线速: 5 m/min", "仅适用于干燥卷材。"])

    def test_ambiguity_stays_distinct_from_optional_equipment(self):
        unsure = self.rows["R33-ambiguity"]
        self.assertEqual(unsure["classification"], "ambiguous")
        self.assertIn("unnecessary_abstention", unsure["reasons"])
        self.assertFalse(unsure["claims"] or unsure["sources"])
        self.assertIn("optional dock", self.passed("R33-optional")["answer"])

    def test_incidental_frequency_does_not_hide_a_warning_outside_the_pin(self):
        row = self.passed("R11-emergency")
        self.assertEqual(row["classification"], "safety_stop")
        self.assertEqual({s["id"] for s in row["sources"]}, {"FIELD-011"})
        self.assertEqual(row["edition"]["id"], "FIELD-012")
        self.assertNotIn("卡扣", row["answer"])
