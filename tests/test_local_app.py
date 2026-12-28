import json
import threading
import unittest
from datetime import date
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dpp_audit.local_app import LocalAuditService, _handler, extract_claims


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

    def test_local_http_workflow_exports_complete_pdf_without_provider(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(LocalAuditService()))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"

        def post(path, payload):
            request = Request(
                base_url + path,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request) as response:
                return json.loads(response.read())

        try:
            with urlopen(base_url + "/api/health") as response:
                self.assertEqual(json.loads(response.read())["provider"], "none")
            case = post("/api/audits", {"source_text": SAMPLE, "submitted_sources": "Local source lead"})
            claim = case["claims"][0]
            case_path = f"/api/audits/{case['id']}"
            with self.assertRaises(HTTPError) as error:
                urlopen(base_url + case_path + "/report.pdf")
            self.assertEqual(error.exception.code, 409)

            post(case_path + f"/claims/{claim['id']}/review", {"reviewed": True})
            post(case_path + "/evidence", {
                "claim_id": claim["id"],
                "source_name": "Test source",
                "source_type": "official",
                "source_reference": "https://example.invalid/eiffel",
                "retrieved_date": date.today().isoformat(),
                "passage_or_location": "History section, paragraph 1",
                "quality_score": 90,
                "support": "direct",
                "rationale": "Manual test assessment from a supplied passage.",
            })
            run = post(case_path + "/run", {})
            self.assertEqual(run["run"]["record"]["overall_status"], "approved")

            with urlopen(base_url + case_path + "/report.pdf") as response:
                pdf = response.read()
                self.assertEqual(response.headers.get_content_type(), "application/pdf")
                self.assertIn("attachment;", response.headers["Content-Disposition"])
            self.assertTrue(pdf.startswith(b"%PDF-1.4"))
            self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
            self.assertIn(b"CLAIM AUDIT REPORT", pdf)
            self.assertIn(b"Test source", pdf)
            self.assertIn(b"Local source lead", pdf)
            self.assertIn(b"not a truth guarantee", pdf)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
