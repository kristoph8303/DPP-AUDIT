import unittest
from datetime import date

from dpp_audit.local_app import LocalAuditService, extract_claims


SAMPLE = "The Eiffel Tower structure was completed in 1889."


class LocalAuditServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = LocalAuditService()
        self.case = self.service.create_case({"source_text": SAMPLE})

    def add_direct_evidence(self, support="direct", quality_score=90):
        return self.service.add_evidence(self.case["id"], {
            "claim_id": self.case["claims"][0]["id"],
            "source_name": "Test source",
            "source_type": "official",
            "source_reference": "https://example.invalid/eiffel",
            "retrieved_date": date.today().isoformat(),
            "passage_or_location": "History section, paragraph 1",
            "quality_score": quality_score,
            "support": support,
            "rationale": "Manual test assessment from a supplied passage.",
        })

    def test_extracts_candidate_claim_with_original_offsets(self):
        claims = extract_claims("Intro.\n  " + SAMPLE + " More words here.")
        expected_start = len("Intro.\n  ")
        self.assertEqual(claims[0]["text"], SAMPLE)
        self.assertEqual(claims[0]["start"], expected_start)
        self.assertEqual(claims[0]["end"], expected_start + len(SAMPLE))

    def test_case_without_manual_evidence_is_indeterminate(self):
        result = self.service.run_case(self.case["id"])
        self.assertEqual(result["run"]["record"]["overall_status"], "indeterminate")

    def test_manual_direct_assessment_runs_through_engine(self):
        self.add_direct_evidence()
        result = self.service.run_case(self.case["id"])
        self.assertEqual(result["run"]["record"]["overall_status"], "approved")
        self.assertIn("not a guarantee", result["run"]["report"])
        self.assertEqual(result["evidence"][0]["assessment"]["assessor_id"], "local-reviewer")

    def test_contradictory_manual_assessment_requires_review(self):
        self.add_direct_evidence(support="contradicted")
        result = self.service.run_case(self.case["id"])
        self.assertEqual(result["run"]["record"]["overall_status"], "review_required")

    def test_low_quality_manual_evidence_does_not_pass(self):
        self.add_direct_evidence(quality_score=69)
        result = self.service.run_case(self.case["id"])
        self.assertEqual(result["run"]["record"]["overall_status"], "indeterminate")

    def test_review_checkbox_state_is_kept_on_case(self):
        result = self.service.set_reviewed(self.case["id"], self.case["claims"][0]["id"], True)
        self.assertTrue(result["claims"][0]["reviewed"])

    def test_sources_must_belong_to_case_claims(self):
        with self.assertRaisesRegex(ValueError, "does not belong"):
            self.service.add_evidence(self.case["id"], {"claim_id": "unrelated"})

    def test_case_requires_nonempty_text(self):
        with self.assertRaisesRegex(ValueError, "source_text"):
            self.service.create_case({"source_text": "  "})


if __name__ == "__main__":
    unittest.main()
