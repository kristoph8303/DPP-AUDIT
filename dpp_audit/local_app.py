"""Local-only HTTP app for exercising the intake and deterministic audit flow."""
from __future__ import annotations

import argparse
import copy
import json
import re
import secrets
import threading
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from pydantic import ValidationError

from .engine import (
    AccessStatus,
    Assessment,
    AssessmentOrigin,
    AssessmentState,
    Condition,
    EvidenceRecord,
    EvidenceRequirement,
    Operator,
    Policy,
    PolicyStatus,
    Requirement,
    Rule,
    RuleReference,
    Support,
    ValidationEngine,
    claim_text_fingerprint,
    evidence_fingerprint,
    human_report,
)

_HERE = Path(__file__).resolve().parent.parent
_UI = _HERE / "ui"
_LOCAL_REVIEWER = "local-reviewer"
_MAX_BODY_BYTES = 1_000_000
_CLAIM_PATTERN = re.compile(
    r"\b(is|are|was|were|has|have|had|will|causes?|caused|increased|decreased|grew|fell|"
    r"opened|completed|founded|invented|created|reported|measured|costs?|worth|first|"
    r"largest|smallest|most|least)\b|\b\d{2,4}\b|%|[$€£]",
    re.IGNORECASE,
)


def _classify(text: str) -> str:
    value = text.lower()
    patterns = (
        ("Financial / Economic", r"[$€£]\s?\d|\b(revenue|profit|cost|price|valuation|budget|salary|worth|economic|inflation|gdp)\b"),
        ("Statistical", r"\b(percent|percentage|rate|average|increased by|decreased by|grew by|fell by)\b|%|\b\d+(?:\.\d+)?\s?(?:million|billion|thousand)\b"),
        ("Health / Medical", r"\b(treats?|treatment|patients?|health|medical|disease|risk|mortality|clinical|medicine|symptom|diagnosis)\b"),
        ("Legal / Regulatory", r"\b(law|legal|regulation|regulated|compliance|statute|requirement|court|rights)\b"),
        ("Scientific / Technical", r"\b(software|hardware|specification|processor|algorithm|protocol|technology|technical|study|research|experiment|scientists?|scientific|measured|observed|sample size)\b"),
        ("Product / Performance", r"\b(product|device|model|performance|battery|speed|durability|efficiency|faster|slower|larger|smaller|higher|lower|cheaper|compared with|compared to)\b"),
        ("Attribution / Quotation", r"\b(said|stated|reported|according to|announced|wrote|testified|quote|quoted|quotation)\b"),
        ("Historical", r"\b(19\d{2}|20\d{2}|18\d{2}|in \d{3,4}|on (?:january|february|march|april|may|june|july|august|september|october|november|december))\b"),
        ("Statistical", r"\b\d+(?:\.\d+)?\b"),
        ("General Factual", r"\b(is|are|was|were|has|have|had|will|causes?|caused|leads? to|resulted in|contributes? to|because of|located|contains?|includes?)\b"),
    )
    for label, pattern in patterns:
        if re.search(pattern, value, re.IGNORECASE):
            return label
    return "Other Verifiable"


def extract_claims(text: str) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    offset = 0
    for line in text.split("\n"):
        for match in re.finditer(r"[^.!?]+(?:[.!?]+|$)", line):
            raw = match.group()
            leading = re.search(r"\S", raw)
            if leading is None:
                continue
            claim_text = raw.strip()
            if len(claim_text.split()) < 5 or not _CLAIM_PATTERN.search(claim_text):
                continue
            start = offset + match.start() + leading.start()
            claim_number = len(claims) + 1
            claims.append({
                "id": f"C-{claim_number:04d}",
                "text": claim_text,
                "start": start,
                "end": start + len(claim_text),
                "type": _classify(claim_text),
                "reviewed": False,
            })
        offset += len(line) + 1
    return claims


class LocalAuditService:
    """In-memory test service; assessment authority is fixed by server configuration."""

    def __init__(self) -> None:
        self._cases: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._engine = ValidationEngine(authorized_assessor_ids={_LOCAL_REVIEWER})

    def create_case(self, data: dict[str, Any]) -> dict[str, Any]:
        text = data.get("source_text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("source_text must contain text")
        if len(text) > 500_000:
            raise ValueError("source_text exceeds the 500000-character limit")
        sources = data.get("submitted_sources", "")
        if not isinstance(sources, str) or len(sources) > 50_000:
            raise ValueError("submitted_sources must be text no longer than 50000 characters")
        claims = extract_claims(text)
        case_id = secrets.token_urlsafe(12)
        case = {
            "id": case_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source_text": text,
            "submitted_sources": sources,
            "claims": claims,
            "evidence": [],
            "run": None,
        }
        with self._lock:
            self._cases[case_id] = case
        return self._public_case(case)

    def list_cases(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"id": case["id"], "created_at": case["created_at"],
                 "claim_count": len(case["claims"])}
                for case in reversed(list(self._cases.values()))
            ]

    def get_case(self, case_id: str) -> dict[str, Any]:
        with self._lock:
            case = self._find_case(case_id)
            return self._public_case(case)

    def add_evidence(self, case_id: str, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            case = self._find_case(case_id)
            claim_id = data.get("claim_id")
            claim = next((item for item in case["claims"] if item["id"] == claim_id), None)
            if claim is None:
                raise ValueError("claim_id does not belong to this case")

            number = len(case["evidence"]) + 1
            evidence = EvidenceRecord(
                evidence_id=f"E-{number:04d}",
                claim_id=claim["id"],
                source_name=data.get("source_name", ""),
                source_type=data.get("source_type", ""),
                source_reference=data.get("source_reference", ""),
                retrieved_date=date.fromisoformat(data.get("retrieved_date", date.today().isoformat())),
                passage_or_location=data.get("passage_or_location", ""),
                access_status=AccessStatus.ACCESSIBLE,
                quality_score=data.get("quality_score", 0),
                claim_text_sha256=claim_text_fingerprint(claim["text"]),
                collected_by="local-source-entry",
                requirement_ids=(f"REQ-{claim['id']}",),
            )
            assessment = Assessment(
                assessment_id=f"A-{number:04d}",
                evidence_id=evidence.evidence_id,
                claim_id=claim["id"],
                support=Support(data.get("support", Support.UNCLEAR.value)),
                origin=AssessmentOrigin.HUMAN,
                state=AssessmentState.ACCEPTED,
                assessor_id=_LOCAL_REVIEWER,
                assessed_at=datetime.now(timezone.utc),
                rationale=data.get("rationale", ""),
                evidence_sha256=evidence_fingerprint(evidence),
                claim_text_sha256=claim_text_fingerprint(claim["text"]),
            )
            case["evidence"].append({"record": evidence, "assessment": assessment})
            case["run"] = None
            return self._public_case(case)

    def set_reviewed(self, case_id: str, claim_id: str, reviewed: bool) -> dict[str, Any]:
        if not isinstance(reviewed, bool):
            raise ValueError("reviewed must be a boolean")
        with self._lock:
            case = self._find_case(case_id)
            claim = next((item for item in case["claims"] if item["id"] == claim_id), None)
            if claim is None:
                raise ValueError("claim_id does not belong to this case")
            claim["reviewed"] = reviewed
            return self._public_case(case)

    def run_case(self, case_id: str) -> dict[str, Any]:
        with self._lock:
            case = self._find_case(case_id)
            if not case["claims"]:
                raise ValueError("the case has no candidate claims to evaluate")
            requirements = tuple(
                Requirement(requirement_id=f"REQ-{claim['id']}", text="At least one accepted direct source assessment is recorded")
                for claim in case["claims"]
            )
            rules = tuple(
                Rule(
                    rule_id=f"RULE-{claim['id']}",
                    rule_version="1",
                    policy_id="LOCAL-TEST",
                    policy_version="1",
                    requirement_id=f"REQ-{claim['id']}",
                    condition=Condition(
                        field=f"claims.{claim['id']}.recorded",
                        operator=Operator.EQ,
                        value=True,
                    ),
                    claim_id_field=f"claims.{claim['id']}.id",
                    claim_text_field=f"claims.{claim['id']}.text",
                    expected_result=True,
                    evidence_requirement=EvidenceRequirement(
                        minimum_count=1,
                        minimum_quality=70,
                        required_support=Support.DIRECT,
                    ),
                )
                for claim in case["claims"]
            )
            policy = Policy(
                policy_id="LOCAL-TEST",
                version="1",
                status=PolicyStatus.ACTIVE,
                effective_date=date(2020, 1, 1),
                requirements=requirements,
                rule_manifest=tuple(RuleReference(rule_id=rule.rule_id, rule_version=rule.rule_version) for rule in rules),
            )
            input_data = {
                "claims": {
                    claim["id"]: {"recorded": True, "id": claim["id"], "text": claim["text"]}
                    for claim in case["claims"]
                }
            }
            evidence = [item["record"] for item in case["evidence"]]
            assessments = [item["assessment"] for item in case["evidence"]]
            run = self._engine.run(policy, rules, input_data, evidence, assessments, date.today())
            case["run"] = {"record": run.model_dump(mode="json"), "report": human_report(run)}
            return self._public_case(case)

    def _find_case(self, case_id: str) -> dict[str, Any]:
        try:
            return self._cases[case_id]
        except KeyError:
            raise KeyError("case not found") from None

    @staticmethod
    def _public_case(case: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": case["id"],
            "created_at": case["created_at"],
            "source_text": case["source_text"],
            "submitted_sources": case["submitted_sources"],
            "claims": copy.deepcopy(case["claims"]),
            "evidence": [
                {
                    "record": item["record"].model_dump(mode="json"),
                    "assessment": item["assessment"].model_dump(mode="json"),
                }
                for item in case["evidence"]
            ],
            "run": copy.deepcopy(case["run"]),
        }


def _handler(service: LocalAuditService) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "DPP-AUDIT-local"

        def do_GET(self) -> None:
            path = unquote(urlsplit(self.path).path)
            if path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif path == "/api/health":
                self._send_json(200, {"ok": True, "provider": "none"})
            elif path == "/api/audits":
                self._send_json(200, {"audits": service.list_cases()})
            elif path.startswith("/api/audits/"):
                case_id = path.removeprefix("/api/audits/")
                self._api_call(lambda: service.get_case(case_id))
            else:
                self._serve_ui(path)

        def do_POST(self) -> None:
            path = unquote(urlsplit(self.path).path)
            try:
                data = self._read_json()
                if path == "/api/audits":
                    result = service.create_case(data)
                elif path.endswith("/evidence") and path.startswith("/api/audits/"):
                    case_id = path.removeprefix("/api/audits/").removesuffix("/evidence").rstrip("/")
                    result = service.add_evidence(case_id, data)
                elif path.endswith("/run") and path.startswith("/api/audits/"):
                    case_id = path.removeprefix("/api/audits/").removesuffix("/run").rstrip("/")
                    result = service.run_case(case_id)
                elif "/claims/" in path and path.endswith("/review"):
                    case_id, claim_part = path.removeprefix("/api/audits/").split("/claims/", 1)
                    claim_id = claim_part.removesuffix("/review").rstrip("/")
                    result = service.set_reviewed(case_id, claim_id, data.get("reviewed"))
                else:
                    self._send_json(404, {"error": "not found"})
                    return
                self._send_json(200, result)
            except KeyError as exc:
                self._send_json(404, {"error": str(exc)})
            except (ValueError, TypeError, ValidationError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)[:300]})

        def _api_call(self, callback) -> None:
            try:
                self._send_json(200, callback())
            except KeyError as exc:
                self._send_json(404, {"error": str(exc)})

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid Content-Length") from None
            if length < 0 or length > _MAX_BODY_BYTES:
                raise ValueError("request body is too large")
            try:
                data = json.loads(self.rfile.read(length))
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ValueError("request body must be valid JSON") from None
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object")
            return data

        def _serve_ui(self, path: str) -> None:
            relative = "index.html" if path in {"/", "/index.html"} else path.lstrip("/")
            target = (_UI / relative).resolve()
            if _UI.resolve() not in target.parents or not target.is_file():
                self._send_json(404, {"error": "not found"})
                return
            content_type = "text/html; charset=utf-8" if target.suffix == ".html" else (
                "text/css; charset=utf-8" if target.suffix == ".css" else "text/javascript; charset=utf-8"
            )
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            print(f"{self.address_string()} - {format % args}")

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the DPP-AUDIT local test interface.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: localhost only)")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        parser.error("this test app is local-only; bind to localhost")
    server = ThreadingHTTPServer((args.host, args.port), _handler(LocalAuditService()))
    print(f"DPP-AUDIT local test app: http://{args.host}:{args.port}/ (no external provider)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local test app.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
