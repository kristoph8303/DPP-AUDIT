"""Hosted HTTP layer around the unchanged deterministic DPP-AUDIT engine."""
from __future__ import annotations

import os
import re
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.middleware.base import BaseHTTPMiddleware

from . import db
from .auth import require_operator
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
from .local_app import _report_pdf, claim_audit_report, extract_claims
from .perplexity_adapter import MAX_QUERY_CHARS, ProviderError, discover_sources

_UI = Path(__file__).resolve().parent.parent / "ui"
_CONSENT_VERSION = "hosted-v1"
_ALLOWED_HOSTS_DEFAULT = {"localhost", "127.0.0.1"}
load_dotenv()


class IntakeRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    source_text: str = Field(min_length=1, max_length=500_000)
    submitted_sources: str = Field(default="", max_length=50_000)
    contact_email: str = Field(default="", max_length=254)
    consent: bool
    external_provider_consent: bool = False


class ClaimReviewRequest(BaseModel):
    status: str = Field(pattern="^(suggested|confirmed|excluded)$")
    text: str | None = Field(default=None, min_length=1, max_length=10_000)
    reviewer_note: str = Field(default="", max_length=2_000)


class EvidenceRequest(BaseModel):
    claim_id: str = Field(min_length=1, max_length=100)
    source_name: str = Field(min_length=1, max_length=200)
    source_type: str = Field(min_length=1, max_length=100)
    source_reference: str = Field(min_length=1, max_length=1_000)
    retrieved_date: date
    published_date: date | None = None
    passage_or_location: str = Field(min_length=1, max_length=5_000)
    access_status: AccessStatus = AccessStatus.ACCESSIBLE
    quality_score: int = Field(ge=0, le=100)
    support: Support
    rationale: str = Field(min_length=1, max_length=2_000)


class HostedSecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        allowed_hosts = {
            host.strip().lower()
            for host in os.getenv(
                "ALLOWED_HOSTS", ",".join(sorted(_ALLOWED_HOSTS_DEFAULT))
            ).split(",")
            if host.strip()
        }
        try:
            request_host = urlsplit("//" + request.headers.get("host", "")).hostname
        except ValueError:
            request_host = None
        if not request_host or request_host.lower() not in allowed_hosts:
            response = JSONResponse({"error": "Host is not allowed."}, status_code=400)
        else:
            content_length = request.headers.get("content-length")
            if content_length:
                try:
                    oversized = int(content_length) > 2_000_000
                except ValueError:
                    oversized = True
                if oversized:
                    response = JSONResponse(
                        {"error": "Request body is too large."}, status_code=413
                    )
                else:
                    response = await call_next(request)
            else:
                response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; object-src 'none'; base-uri 'self'; "
            "frame-ancestors 'none'"
        )
        response.headers["Cache-Control"] = "no-store"
        return response


def create_app() -> FastAPI:
    intake_requests: dict[str, deque[float]] = defaultdict(deque)
    rate_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        db.init_db()
        retention_days = int(os.getenv("RETENTION_DAYS", "90"))
        purged_count = db.purge_expired_cases(retention_days)
        if purged_count:
            with db.connect() as conn:
                db.log_event(
                    conn,
                    case_id=None,
                    actor="system",
                    action="retention_purge",
                    detail={"deleted_case_count": purged_count},
                )
        yield

    app = FastAPI(
        title="DPP-AUDIT Hosted Review Workflow",
        version="1.0",
        lifespan=lifespan,
    )
    app.add_middleware(HostedSecurityMiddleware)

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException):
        headers = exc.headers or {}
        return JSONResponse(
            {"error": exc.detail, "detail": exc.detail},
            status_code=exc.status_code,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def request_error_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            {"error": "Invalid request.", "detail": exc.errors()},
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    def enforce_intake_limit(request: Request) -> None:
        limit = int(os.getenv("INTAKE_RATE_LIMIT", "10"))
        window = int(os.getenv("INTAKE_RATE_WINDOW_SECONDS", "3600"))
        if limit < 1 or window < 1:
            raise HTTPException(
                status_code=503, detail="Intake rate limiting is misconfigured."
            )
        client_ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        with rate_lock:
            recent = intake_requests[client_ip]
            while recent and now - recent[0] >= window:
                recent.popleft()
            if len(recent) >= limit:
                raise HTTPException(
                    status_code=429,
                    detail="Intake rate limit reached. Try again later.",
                    headers={"Retry-After": str(window)},
                )
            recent.append(now)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {
            "ok": "true",
            "provider": "perplexity" if os.getenv("PERPLEXITY_API_KEY") else "none",
            "source_search_available": str(bool(os.getenv("PERPLEXITY_API_KEY"))).lower(),
            "service": "hosted",
        }

    @app.post("/api/audits", status_code=status.HTTP_201_CREATED)
    def submit_intake(payload: IntakeRequest, request: Request) -> dict[str, Any]:
        enforce_intake_limit(request)
        if not payload.source_text.strip():
            raise HTTPException(status_code=422, detail="source_text must contain text.")
        if not payload.consent:
            raise HTTPException(
                status_code=422,
                detail="Consent to store and review the submitted material is required.",
            )
        if payload.contact_email and not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+", payload.contact_email.strip()
        ):
            raise HTTPException(status_code=422, detail="contact_email is invalid.")
        claims = [
            {
                "id": item["id"],
                "text": item["text"],
                "start_offset": item["start"],
                "end_offset": item["end"],
                "type": item["type"],
            }
            for item in extract_claims(payload.source_text)
        ]
        case = db.create_case(
            source_text=payload.source_text,
            submitted_sources=payload.submitted_sources,
            contact_email=payload.contact_email,
            consent_version=_CONSENT_VERSION,
            external_provider_consent=payload.external_provider_consent,
            suggested_claims=claims,
        )
        return {
            "id": case["id"],
            "created_at": case["created_at"],
            "claims": case["claims"],
        }

    @app.get("/api/audits", dependencies=[Depends(require_operator)])
    def list_audits() -> dict[str, Any]:
        return {"audits": db.list_cases()}

    @app.get("/api/audits/{case_id}", dependencies=[Depends(require_operator)])
    def get_audit(case_id: str) -> dict[str, Any]:
        case = db.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        return case

    @app.post(
        "/api/audits/{case_id}/claims/{claim_id}/review",
        dependencies=[Depends(require_operator)],
    )
    def review_claim(
        case_id: str,
        claim_id: str,
        payload: ClaimReviewRequest,
        actor: str = Depends(require_operator),
    ) -> dict[str, Any]:
        if not db.set_claim_status(
            case_id,
            claim_id,
            status=payload.status,
            text=payload.text,
            reviewer_note=payload.reviewer_note,
            actor=actor,
        ):
            if db.get_case(case_id) is None:
                raise HTTPException(status_code=404, detail="Case not found.")
            raise HTTPException(status_code=404, detail="Claim not found.")
        return db.get_case(case_id) or {}

    @app.post(
        "/api/audits/{case_id}/claims/{claim_id}/sources/search",
        dependencies=[Depends(require_operator)],
    )
    def search_claim_sources(
        case_id: str,
        claim_id: str,
        actor: str = Depends(require_operator),
    ) -> dict[str, Any]:
        case = db.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        if not case["external_provider_consent"]:
            raise HTTPException(
                status_code=409,
                detail="Customer consent for external source discovery is required.",
            )
        claim = next(
            (item for item in case["claims"] if item["id"] == claim_id),
            None,
        )
        if claim is None:
            raise HTTPException(status_code=404, detail="Claim not found.")
        if claim["status"] != "confirmed":
            raise HTTPException(
                status_code=409,
                detail="Confirm the claim before searching for sources.",
            )
        if len(claim["text"].strip()) > MAX_QUERY_CHARS:
            raise HTTPException(
                status_code=422,
                detail=f"Claim text must be {MAX_QUERY_CHARS} characters or fewer for source discovery.",
            )
        if not os.getenv("PERPLEXITY_API_KEY"):
            raise HTTPException(
                status_code=503,
                detail="Source discovery is not configured.",
            )
        existing = db.get_source_search(case_id, claim_id)
        if existing is not None:
            if existing["status"] == "running":
                raise HTTPException(
                    status_code=409,
                    detail="A source search for this claim is already in progress.",
                )
            return existing
        if not db.start_source_search(case_id, claim_id, actor=actor):
            existing = db.get_source_search(case_id, claim_id)
            if existing is not None:
                return existing
            raise HTTPException(status_code=409, detail="Source search could not start.")
        try:
            candidates = discover_sources(
                claim["text"],
                max_results=5,
                max_retries=0,
            )
        except (ProviderError, RuntimeError, ValueError) as exc:
            db.fail_source_search(case_id, claim_id, actor=actor)
            raise HTTPException(
                status_code=502,
                detail="Source provider search failed. This claim's one search attempt has been used.",
            ) from exc
        results = [
            {
                "id": f"SRC-{uuid.uuid4().hex}",
                **candidate.to_dict(),
            }
            for candidate in candidates
        ]
        db.finish_source_search(
            case_id,
            claim_id,
            results=results,
            actor=actor,
        )
        return db.get_source_search(case_id, claim_id) or {}

    @app.post(
        "/api/audits/{case_id}/evidence",
        dependencies=[Depends(require_operator)],
    )
    def add_evidence(
        case_id: str,
        payload: EvidenceRequest,
        actor: str = Depends(require_operator),
    ) -> dict[str, Any]:
        if db.get_case(case_id) is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        evidence_id = f"E-{uuid.uuid4().hex}"
        claim = next(
            (
                item for item in (db.get_case(case_id) or {}).get("claims", [])
                if item["id"] == payload.claim_id
            ),
            None,
        )
        if claim is None:
            raise HTTPException(status_code=404, detail="Claim not found.")
        if claim["status"] != "confirmed":
            raise HTTPException(
                status_code=409,
                detail="Confirm the claim before attaching evidence.",
            )
        try:
            record = EvidenceRecord(
                evidence_id=evidence_id,
                claim_id=payload.claim_id,
                source_name=payload.source_name,
                source_type=payload.source_type,
                source_reference=payload.source_reference,
                retrieved_date=payload.retrieved_date,
                published_date=payload.published_date,
                passage_or_location=payload.passage_or_location,
                access_status=payload.access_status,
                quality_score=payload.quality_score,
                claim_text_sha256=claim_text_fingerprint(claim["text"]),
                collected_by=None,
                requirement_ids=(f"REQ-{payload.claim_id}",),
            )
            assessment = Assessment(
                assessment_id=f"A-{uuid.uuid4().hex}",
                evidence_id=record.evidence_id,
                claim_id=payload.claim_id,
                support=payload.support,
                origin=AssessmentOrigin.HUMAN,
                state=AssessmentState.ACCEPTED,
                assessor_id=actor,
                assessed_at=datetime.now(timezone.utc),
                rationale=payload.rationale,
                evidence_sha256=evidence_fingerprint(record),
                claim_text_sha256=claim_text_fingerprint(claim["text"]),
            )
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        try:
            db.add_evidence(
                case_id,
                payload.claim_id,
                record=record.model_dump(mode="json"),
                assessment=assessment.model_dump(mode="json"),
                actor=actor,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return db.get_case(case_id) or {}

    @app.post(
        "/api/audits/{case_id}/run",
        dependencies=[Depends(require_operator)],
    )
    def run_audit(
        case_id: str,
        actor: str = Depends(require_operator),
    ) -> dict[str, Any]:
        case = db.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        confirmed = [claim for claim in case["claims"] if claim["status"] == "confirmed"]
        if not confirmed:
            raise HTTPException(
                status_code=409,
                detail="Confirm at least one claim before running the assessment.",
            )
        requirements = tuple(
            Requirement(
                requirement_id=f"REQ-{claim['id']}",
                text="At least one accepted direct source assessment is recorded",
            )
            for claim in confirmed
        )
        rules = tuple(
            Rule(
                rule_id=f"RULE-{claim['id']}",
                rule_version="1",
                policy_id="HOSTED-REVIEW",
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
            for claim in confirmed
        )
        policy = Policy(
            policy_id="HOSTED-REVIEW",
            version="1",
            status=PolicyStatus.ACTIVE,
            effective_date=date(2020, 1, 1),
            requirements=requirements,
            rule_manifest=tuple(
                RuleReference(rule_id=rule.rule_id, rule_version=rule.rule_version)
                for rule in rules
            ),
        )
        confirmed_ids = {claim["id"] for claim in confirmed}
        evidence_items = [
            item for item in case["evidence"]
            if item["record"]["claim_id"] in confirmed_ids
        ]
        records = [EvidenceRecord.model_validate(item["record"]) for item in evidence_items]
        assessments = [
            Assessment.model_validate(item["assessment"]) for item in evidence_items
        ]
        input_data = {
            "claims": {
                claim["id"]: {
                    "recorded": True,
                    "id": claim["id"],
                    "text": claim["text"],
                }
                for claim in confirmed
            }
        }
        evaluation_date = date.today()
        run = ValidationEngine(authorized_assessor_ids={actor}).run(
            policy,
            rules,
            input_data,
            records,
            assessments,
            evaluation_date,
        )
        serialized = {
            "record": run.model_dump(mode="json"),
            "report": human_report(run),
            "snapshot": {
                "policy": policy.model_dump(mode="json"),
                "rules": [rule.model_dump(mode="json") for rule in rules],
                "input_data": input_data,
                "evidence": [item.model_dump(mode="json") for item in records],
                "assessments": [item.model_dump(mode="json") for item in assessments],
            },
        }
        db.save_run(case_id, run_result=serialized, actor=actor)
        return db.get_case(case_id) or {}

    @app.get(
        "/api/audits/{case_id}/report.pdf",
        dependencies=[Depends(require_operator)],
    )
    def download_report(case_id: str) -> Response:
        case = db.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        if case["run"] is None:
            raise HTTPException(
                status_code=409,
                detail="Run the deterministic assessment before downloading a report.",
            )
        report = claim_audit_report(
            case,
            storage_description=(
                "Case records are persisted in SQLite and should be handled "
                "according to the configured retention policy."
            ),
        )
        return Response(
            content=_report_pdf(report),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="claim-audit-{case_id}.pdf"'
            },
        )

    @app.delete(
        "/api/audits/{case_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(require_operator)],
    )
    def delete_audit(
        case_id: str,
        actor: str = Depends(require_operator),
    ) -> Response:
        if not db.delete_case(case_id, actor=actor):
            raise HTTPException(status_code=404, detail="Case not found.")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/")
    def customer_page() -> FileResponse:
        return FileResponse(_UI / "index.html")

    @app.get("/operator.html", dependencies=[Depends(require_operator)])
    def operator_page() -> FileResponse:
        return FileResponse(_UI / "operator.html")

    @app.get("/{asset_path:path}")
    def ui_asset(asset_path: str) -> FileResponse:
        target = (_UI / asset_path).resolve()
        if _UI.resolve() not in target.parents or not target.is_file():
            raise HTTPException(status_code=404, detail="Not found.")
        return FileResponse(target)

    return app


app = create_app()
