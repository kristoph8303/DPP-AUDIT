"""SQLite persistence for the hosted review workflow."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_db_path() -> Path:
    path = Path(os.getenv("DATABASE_PATH", "data/dpp_audit.db"))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(get_db_path(), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def log_event(
    conn: sqlite3.Connection,
    *,
    case_id: str | None,
    actor: str,
    action: str,
    detail: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """INSERT INTO audit_events (case_id, actor, action, detail_json, created_at)
           VALUES (?, ?, ?, ?, ?)""",
        (case_id, actor, action, json.dumps(detail or {}, sort_keys=True), utc_now()),
    )


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS cases (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'received',
                contact_email TEXT NOT NULL DEFAULT '',
                source_text TEXT NOT NULL,
                submitted_sources TEXT NOT NULL DEFAULT '',
                consent_accepted INTEGER NOT NULL DEFAULT 0,
                consent_version TEXT NOT NULL DEFAULT 'pilot-v1',
                consent_at TEXT,
                external_provider_consent INTEGER NOT NULL DEFAULT 0,
                last_run_json TEXT
            );
            CREATE TABLE IF NOT EXISTS claims (
                id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL,
                text TEXT NOT NULL,
                start_offset INTEGER,
                end_offset INTEGER,
                type TEXT NOT NULL DEFAULT 'Other Verifiable',
                status TEXT NOT NULL DEFAULT 'suggested',
                reviewer_note TEXT NOT NULL DEFAULT '',
                updated_by TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS evidence_records (
                id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL,
                claim_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                reviewed_by TEXT NOT NULL,
                reviewed_at TEXT NOT NULL,
                FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE,
                FOREIGN KEY (claim_id) REFERENCES claims(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS source_searches (
                case_id TEXT NOT NULL,
                claim_id TEXT NOT NULL,
                status TEXT NOT NULL,
                searched_at TEXT NOT NULL,
                results_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (case_id, claim_id),
                FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE,
                FOREIGN KEY (claim_id) REFERENCES claims(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            """
        )


def purge_expired_cases(retention_days: int) -> int:
    if retention_days < 1:
        raise ValueError("RETENTION_DAYS must be at least 1")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    with connect() as conn:
        cursor = conn.execute("DELETE FROM cases WHERE created_at < ?", (cutoff,))
        return cursor.rowcount


def create_case(
    *,
    source_text: str,
    submitted_sources: str,
    contact_email: str,
    consent_version: str,
    external_provider_consent: bool,
    suggested_claims: list[dict[str, Any]],
) -> dict[str, Any]:
    case_id = f"case_{uuid.uuid4().hex}"
    now = utc_now()
    with connect() as conn:
        conn.execute(
            """INSERT INTO cases (
                 id, created_at, updated_at, status, contact_email, source_text,
                 submitted_sources, consent_accepted, consent_version, consent_at,
                 external_provider_consent
               ) VALUES (?, ?, ?, 'received', ?, ?, ?, 1, ?, ?, ?)""",
            (
                case_id, now, now, contact_email.strip(), source_text, submitted_sources,
                consent_version, now, int(external_provider_consent),
            ),
        )
        for item in suggested_claims:
            conn.execute(
                """INSERT INTO claims (
                     id, case_id, text, start_offset, end_offset, type, status, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, 'suggested', ?)""",
                (
                    item["id"], case_id, item["text"], item.get("start_offset"),
                    item.get("end_offset"), item.get("type", "Other Verifiable"), now,
                ),
            )
        log_event(
            conn,
            case_id=case_id,
            actor="intake",
            action="case_created",
            detail={
                "consent_version": consent_version,
                "external_provider_consent": external_provider_consent,
                "suggested_claim_count": len(suggested_claims),
            },
        )
    return get_case(case_id) or {}


def list_cases() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT c.id, c.created_at, c.updated_at, c.status, c.contact_email,
                      c.consent_accepted, c.consent_version, c.external_provider_consent,
                      COUNT(cl.id) AS claim_count
               FROM cases c LEFT JOIN claims cl ON cl.case_id = c.id
               GROUP BY c.id ORDER BY c.created_at DESC"""
        ).fetchall()
    return [dict(row) for row in rows]


def get_case(case_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if not row:
            return None
        case = dict(row)
        case["consent_accepted"] = bool(case["consent_accepted"])
        case["external_provider_consent"] = bool(case["external_provider_consent"])
        case["run"] = json.loads(case["last_run_json"]) if case["last_run_json"] else None
        case.pop("last_run_json", None)
        claims = conn.execute(
            """SELECT * FROM claims WHERE case_id = ?
               ORDER BY start_offset IS NULL, start_offset, id""",
            (case_id,),
        ).fetchall()
        case["claims"] = [dict(claim) for claim in claims]
        evidence_rows = conn.execute(
            "SELECT * FROM evidence_records WHERE case_id = ? ORDER BY reviewed_at ASC",
            (case_id,),
        ).fetchall()
        case["evidence"] = []
        for evidence_row in evidence_rows:
            stored = json.loads(evidence_row["payload_json"])
            case["evidence"].append({
                "record": stored["record"],
                "assessment": stored["assessment"],
                "reviewed_by": evidence_row["reviewed_by"],
                "reviewed_at": evidence_row["reviewed_at"],
            })
        search_rows = conn.execute(
            """SELECT claim_id, status, searched_at, results_json
               FROM source_searches WHERE case_id = ? ORDER BY searched_at ASC""",
            (case_id,),
        ).fetchall()
        case["source_searches"] = [
            {
                "claim_id": search["claim_id"],
                "status": search["status"],
                "searched_at": search["searched_at"],
                "results": json.loads(search["results_json"]),
            }
            for search in search_rows
        ]
        events = conn.execute(
            """SELECT actor, action, detail_json, created_at
               FROM audit_events WHERE case_id = ? ORDER BY id ASC""",
            (case_id,),
        ).fetchall()
        case["audit_trail"] = [
            {
                "actor": event["actor"],
                "action": event["action"],
                "detail": json.loads(event["detail_json"]),
                "created_at": event["created_at"],
            }
            for event in events
        ]
    return case


def get_source_search(case_id: str, claim_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            """SELECT claim_id, status, searched_at, results_json
               FROM source_searches WHERE case_id = ? AND claim_id = ?""",
            (case_id, claim_id),
        ).fetchone()
    if row is None:
        return None
    return {
        "claim_id": row["claim_id"],
        "status": row["status"],
        "searched_at": row["searched_at"],
        "results": json.loads(row["results_json"]),
    }


def start_source_search(case_id: str, claim_id: str, *, actor: str) -> bool:
    now = utc_now()
    with connect() as conn:
        try:
            conn.execute(
                """INSERT INTO source_searches
                   (case_id, claim_id, status, searched_at)
                   VALUES (?, ?, 'running', ?)""",
                (case_id, claim_id, now),
            )
        except sqlite3.IntegrityError:
            return False
        log_event(
            conn,
            case_id=case_id,
            actor=actor,
            action="source_discovery_started",
            detail={"claim_id": claim_id, "provider": "perplexity"},
        )
    return True


def finish_source_search(
    case_id: str,
    claim_id: str,
    *,
    results: list[dict[str, str]],
    actor: str,
) -> None:
    with connect() as conn:
        conn.execute(
            """UPDATE source_searches
               SET status = 'completed', results_json = ?
               WHERE case_id = ? AND claim_id = ? AND status = 'running'""",
            (json.dumps(results, sort_keys=True), case_id, claim_id),
        )
        log_event(
            conn,
            case_id=case_id,
            actor=actor,
            action="source_discovery_completed",
            detail={"claim_id": claim_id, "candidate_count": len(results)},
        )


def fail_source_search(case_id: str, claim_id: str, *, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            """UPDATE source_searches SET status = 'failed'
               WHERE case_id = ? AND claim_id = ? AND status = 'running'""",
            (case_id, claim_id),
        )
        log_event(
            conn,
            case_id=case_id,
            actor=actor,
            action="source_discovery_failed",
            detail={"claim_id": claim_id, "provider": "perplexity"},
        )


def set_claim_status(
    case_id: str,
    claim_id: str,
    *,
    status: str,
    text: str | None,
    reviewer_note: str,
    actor: str,
) -> bool:
    if status not in {"suggested", "confirmed", "excluded"}:
        raise ValueError("Invalid claim status.")
    now = utc_now()
    with connect() as conn:
        existing = conn.execute(
            "SELECT id, text FROM claims WHERE case_id = ? AND id = ?",
            (case_id, claim_id),
        ).fetchone()
        if not existing:
            return False
        new_text = text.strip() if text is not None and text.strip() else existing["text"]
        conn.execute(
            """UPDATE claims SET text = ?, status = ?, reviewer_note = ?,
                      updated_by = ?, updated_at = ?
               WHERE case_id = ? AND id = ?""",
            (new_text, status, reviewer_note.strip(), actor, now, case_id, claim_id),
        )
        conn.execute(
            "UPDATE cases SET updated_at = ?, status = 'in_review', last_run_json = NULL WHERE id = ?",
            (now, case_id),
        )
        log_event(
            conn, case_id=case_id, actor=actor, action="claim_updated",
            detail={"claim_id": claim_id, "status": status},
        )
    return True


def add_evidence(
    case_id: str,
    claim_id: str,
    *,
    record: dict[str, Any],
    assessment: dict[str, Any],
    actor: str,
) -> str | None:
    now = utc_now()
    evidence_id = record["evidence_id"]
    with connect() as conn:
        claim = conn.execute(
            "SELECT id, status FROM claims WHERE case_id = ? AND id = ?",
            (case_id, claim_id),
        ).fetchone()
        if not claim:
            return None
        if claim["status"] != "confirmed":
            raise ValueError("Claim must be confirmed by a reviewer before attaching evidence.")
        if record["claim_id"] != claim_id or assessment["claim_id"] != claim_id:
            raise ValueError("Evidence and assessment must refer to the selected claim.")
        conn.execute(
            """INSERT INTO evidence_records
               (id, case_id, claim_id, payload_json, reviewed_by, reviewed_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                evidence_id, case_id, claim_id,
                json.dumps({"record": record, "assessment": assessment}, sort_keys=True),
                actor, now,
            ),
        )
        conn.execute(
            "UPDATE cases SET updated_at = ?, last_run_json = NULL WHERE id = ?",
            (now, case_id),
        )
        log_event(
            conn, case_id=case_id, actor=actor, action="evidence_reviewed",
            detail={"claim_id": claim_id, "evidence_id": evidence_id},
        )
    return evidence_id


def save_run(
    case_id: str,
    *,
    run_result: dict[str, Any],
    actor: str,
) -> None:
    now = utc_now()
    with connect() as conn:
        conn.execute(
            "UPDATE cases SET last_run_json = ?, status = 'assessed', updated_at = ? WHERE id = ?",
            (json.dumps(run_result, sort_keys=True), now, case_id),
        )
        log_event(
            conn, case_id=case_id, actor=actor, action="engine_run_completed",
            detail={"summary_status": run_result["record"]["overall_status"]},
        )


def delete_case(case_id: str, *, actor: str) -> bool:
    with connect() as conn:
        cursor = conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))
        if cursor.rowcount == 0:
            return False
        log_event(conn, case_id=case_id, actor=actor, action="case_deleted")
    return True
