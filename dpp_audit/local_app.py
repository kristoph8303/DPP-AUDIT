"""Local-only HTTP app for exercising the intake and deterministic audit flow."""
from __future__ import annotations

import argparse
import copy
import json
import re
import secrets
import threading
import textwrap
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


def claim_audit_report(
    case: dict[str, Any],
    *,
    storage_description: str = "Cases exist only in memory and disappear when the local app stops.",
) -> str:
    """Render the complete intake, claim, evidence and deterministic-run record."""
    run = case.get("run")
    if run is None:
        raise ValueError("run DPP-AUDIT before exporting the claim audit report")

    record = run["record"]
    rule_by_requirement = {result["requirement_id"]: result for result in record["rule_results"]}
    reviewed_count = sum(
        1 for claim in case["claims"]
        if claim.get("status") == "confirmed" or claim.get("reviewed", False)
    )
    lines = [
        "CLAIM AUDIT REPORT",
        "==================",
        f"Case ID: {case['id']}",
        f"Case created: {case['created_at']}",
        f"Report generated: {datetime.now(timezone.utc).isoformat()}",
        f"Claims reviewed: {reviewed_count} of {len(case['claims'])}",
        "Evaluation provider: none (deterministic local engine)",
        "",
        "RESULT SUMMARY",
        "--------------",
        f"Overall status: {record['overall_status'].upper()}",
        "Interpretation: rules-based result on supplied records only; not a truth guarantee.",
        "",
        "CANDIDATE CLAIMS AND MANUAL EVIDENCE",
        "------------------------------------",
    ]
    for index, claim in enumerate(case["claims"], start=1):
        result = rule_by_requirement.get(f"REQ-{claim['id']}")
        lines.extend([
            "",
            f"Claim {index}: {claim['id']}",
            f"Text: {claim['text']}",
            f"Type: {claim['type']}",
            f"Human claim review: {claim.get('status', 'confirmed' if claim.get('reviewed') else 'suggested')}",
            f"Rule evaluation: {result['status'].upper() if result else 'NOT RUN'}",
            f"Evaluation detail: {result['reason'] if result else 'No matching rule result.'}",
        ])
        evidence = [
            item for item in case["evidence"]
            if item["record"]["claim_id"] == claim["id"]
        ]
        if not evidence:
            lines.append("Manual evidence: none entered.")
            continue
        lines.append(f"Manual evidence records: {len(evidence)}")
        for item in evidence:
            source = item["record"]
            assessment = item["assessment"]
            lines.extend([
                f"  Evidence ID: {source['evidence_id']}; assessment ID: {assessment['assessment_id']}",
                f"  Source: {source['source_name']} ({source['source_type']})",
                f"  Reference: {source['source_reference']}",
                f"  Retrieved: {source['retrieved_date']}; quality: {source['quality_score']}/100",
                f"  Access status: {source['access_status']}",
                f"  Passage/location: {source['passage_or_location']}",
                f"  Collected by: {source['collected_by'] or 'not recorded'}",
                f"  Assessment: {assessment['support']} ({assessment['state']}; {assessment['origin']})",
                f"  Assessor: {assessment['assessor_id']} at {assessment['assessed_at']}",
                f"  Rationale: {assessment['rationale']}",
            ])
            if source["published_date"]:
                lines.append(f"  Published: {source['published_date']}")

    lines.extend(["", "CUSTOMER-SUPPLIED SOURCE LEADS", "------------------------------"])
    lines.append(case["submitted_sources"] or "None supplied.")
    lines.extend([
        "",
        "ORIGINAL INTAKE MATERIAL",
        "------------------------",
        case["source_text"],
        "",
        "DETERMINISTIC ENGINE REPORT",
        "---------------------------",
        run["report"].rstrip(),
        "",
        "LIMITATIONS",
        "-----------",
        "Candidate extraction is heuristic. Source leads and manually entered evidence",
        "are not fetched, authenticated, or independently verified by this app.",
        "The report records structured rule evaluation and does not prove that passages",
        "support claims or replace expert review. Cases exist only in memory and disappear",
        storage_description,
    ])
    return "\n".join(lines) + "\n"


def _pdf_string(value: str) -> bytes:
    encoded = value.encode("cp1252", errors="replace")
    return encoded.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _report_pdf(report: str) -> bytes:
    """Create a small, dependency-free, paginated PDF for local report downloads."""
    lines: list[str] = []
    for paragraph in report.splitlines():
        if not paragraph:
            lines.append("")
        else:
            lines.extend(textwrap.wrap(
                paragraph, width=96, break_long_words=True, break_on_hyphens=False,
            ) or [""])
    page_lines = [lines[index:index + 56] for index in range(0, len(lines), 56)] or [[]]
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_ids = []
    for page_number, content_lines in enumerate(page_lines, start=1):
        page_id = 4 + (page_number - 1) * 2
        content_id = page_id + 1
        page_ids.append(page_id)
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
        content = bytearray(b"BT /F1 9 Tf 54 756 Td 12 TL\n")
        for line in content_lines:
            content.extend(b"(" + _pdf_string(line) + b") Tj T*\n")
        content.extend(
            f"ET\nBT /F1 8 Tf 520 30 Td (Page {page_number} of {len(page_lines)}) Tj ET\n".encode("ascii")
        )
        objects[content_id] = (
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
            + bytes(content)
            + b"endstream"
        )
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for object_id in range(1, max(objects) + 1):
        offsets.append(len(pdf))
        pdf.extend(f"{object_id} 0 obj\n".encode("ascii"))
        pdf.extend(objects[object_id])
        pdf.extend(b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(pdf)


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

    def set_reviewed(self, case_id: str, claim_id: str, reviewed: bool | str) -> dict[str, Any]:
        if isinstance(reviewed, str):
            if reviewed not in {"confirmed", "excluded", "suggested"}:
                raise ValueError("invalid claim status")
            status = reviewed
            is_reviewed = status == "confirmed"
        elif isinstance(reviewed, bool):
            status = "confirmed" if reviewed else "suggested"
            is_reviewed = reviewed
        else:
            raise ValueError("reviewed must be a boolean or valid claim status")
        with self._lock:
            case = self._find_case(case_id)
            claim = next((item for item in case["claims"] if item["id"] == claim_id), None)
            if claim is None:
                raise ValueError("claim_id does not belong to this case")
            claim["reviewed"] = is_reviewed
            claim["status"] = status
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
                self._send_json(200, {"ok": True, "provider": "none", "service": "local"})
            elif path.startswith("/api/audits/") and path.endswith("/report.pdf"):
                case_id = path.removeprefix("/api/audits/").removesuffix("/report.pdf").rstrip("/")
                self._send_report_pdf(case_id)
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
                    reviewed = data.get("reviewed")
                    if "status" in data:
                        if data["status"] not in {"confirmed", "excluded", "suggested"}:
                            raise ValueError("invalid claim status")
                        reviewed = data["status"]
                    result = service.set_reviewed(case_id, claim_id, reviewed)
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

        def _send_report_pdf(self, case_id: str) -> None:
            try:
                case = service.get_case(case_id)
                pdf = _report_pdf(claim_audit_report(case))
            except KeyError as exc:
                self._send_json(404, {"error": str(exc)})
                return
            except ValueError as exc:
                self._send_json(409, {"error": str(exc)})
                return
            filename = re.sub(r"[^A-Za-z0-9._-]", "_", case_id)
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", f'attachment; filename="claim-audit-{filename}.pdf"')
            self.send_header("Content-Length", str(len(pdf)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(pdf)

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
