import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

from dpp_audit.auth import hash_password
from dpp_audit import db
from dpp_audit.web_app import create_app


SAMPLE = "The Eiffel Tower structure was completed in 1889."


class HostedWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {
            "DATABASE_PATH": os.path.join(self.temporary_directory.name, "cases.db"),
            "OPERATOR_USERNAME": "reviewer",
            "OPERATOR_PASSWORD_HASH": hash_password("test-password", "test-salt"),
            "ALLOWED_HOSTS": "testserver",
            "INTAKE_RATE_LIMIT": "20",
            "INTAKE_RATE_WINDOW_SECONDS": "3600",
            "RETENTION_DAYS": "90",
        })
        self.environment.start()
        self.client_context = TestClient(create_app())
        self.client = self.client_context.__enter__()
        self.operator = ("reviewer", "test-password")

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        self.environment.stop()
        self.temporary_directory.cleanup()

    def submit(self, **overrides):
        payload = {
            "source_text": SAMPLE,
            "submitted_sources": "Customer source lead",
            "contact_email": "",
            "consent": True,
            "external_provider_consent": False,
        }
        payload.update(overrides)
        return self.client.post("/api/audits", json=payload)

    def evidence_payload(self, claim_id):
        return {
            "claim_id": claim_id,
            "source_name": "Official source",
            "source_type": "official",
            "source_reference": "https://example.invalid/eiffel",
            "retrieved_date": date.today().isoformat(),
            "published_date": None,
            "passage_or_location": "History section, paragraph 1",
            "access_status": "accessible",
            "quality_score": 90,
            "support": "direct",
            "rationale": "The reviewed passage states the same completion date.",
        }

    def test_authentication_and_required_customer_consent(self):
        self.assertEqual(self.client.get("/api/audits").status_code, 401)
        self.assertEqual(self.client.get("/operator.html").status_code, 401)
        self.assertIn(
            "frame-ancestors 'none'",
            self.client.get("/").headers["content-security-policy"],
        )
        self.assertEqual(
            self.client.get("/api/audits", auth=self.operator).status_code, 200
        )
        response = self.submit(consent=False)
        self.assertEqual(response.status_code, 422)
        self.assertIn("consent", response.json()["error"].lower())
        self.assertEqual(self.submit(contact_email="not-an-email").status_code, 422)

    def test_confirmation_evidence_gate_deterministic_run_and_pdf(self):
        case_response = self.submit()
        self.assertEqual(case_response.status_code, 201)
        case = case_response.json()
        claim = case["claims"][0]
        self.assertNotIn("contact_email", case)
        self.assertEqual(claim["status"], "suggested")

        report_url = f"/api/audits/{case['id']}/report.pdf"
        self.assertEqual(
            self.client.get(report_url, auth=self.operator).status_code, 409
        )
        evidence_url = f"/api/audits/{case['id']}/evidence"
        self.assertEqual(
            self.client.post(
                evidence_url, json=self.evidence_payload(claim["id"]), auth=self.operator
            ).status_code,
            409,
        )
        run_url = f"/api/audits/{case['id']}/run"
        self.assertEqual(
            self.client.post(run_url, json={}, auth=self.operator).status_code, 409
        )

        review_url = f"/api/audits/{case['id']}/claims/{claim['id']}/review"
        confirmed = self.client.post(
            review_url, json={"status": "confirmed"}, auth=self.operator
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["claims"][0]["updated_by"], "reviewer")
        evidence = self.client.post(
            evidence_url,
            json=self.evidence_payload(claim["id"]),
            auth=self.operator,
        )
        self.assertEqual(evidence.status_code, 200)
        run = self.client.post(run_url, json={}, auth=self.operator)
        self.assertEqual(run.status_code, 200)
        self.assertEqual(run.json()["run"]["record"]["overall_status"], "approved")
        self.assertIn("snapshot", run.json()["run"])

        report = self.client.get(report_url, auth=self.operator)
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.headers["content-type"], "application/pdf")
        self.assertTrue(report.content.startswith(b"%PDF-1.4"))
        self.assertIn(b"human claim review", report.content.lower())

    def test_sqlite_persists_case_and_delete_removes_customer_data(self):
        case = self.submit().json()
        case_id = case["id"]
        with db.connect() as conn:
            stored = conn.execute(
                "SELECT consent_accepted, consent_version FROM cases WHERE id = ?",
                (case_id,),
            ).fetchone()
        self.assertEqual(stored["consent_accepted"], 1)
        self.assertEqual(stored["consent_version"], "hosted-v1")
        response = self.client.get(f"/api/audits/{case_id}", auth=self.operator)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["source_text"], SAMPLE)
        with TestClient(create_app()) as second_client:
            restored = second_client.get(
                f"/api/audits/{case_id}", auth=self.operator
            )
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["source_text"], SAMPLE)
        deleted = self.client.delete(
            f"/api/audits/{case_id}", auth=self.operator
        )
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(
            self.client.get(f"/api/audits/{case_id}", auth=self.operator).status_code,
            404,
        )

    def test_public_intake_is_rate_limited(self):
        with patch.dict(os.environ, {"INTAKE_RATE_LIMIT": "1"}):
            self.assertEqual(self.submit().status_code, 201)
            limited = self.submit()
        self.assertEqual(limited.status_code, 429)


if __name__ == "__main__":
    unittest.main()
