# DPP-AUDIT — deterministic-first freeze candidate

**Status: review candidate only. It is not frozen, production-ready, or independently certified.** This package uses the source-backed hardened 1.1.0 candidate as its base. The exact 1.2.0-pre-freeze source and tests were not recoverable from the referenced chat or available workspaces, so the three-way source comparison is incomplete; see [candidate comparison](docs/CANDIDATE_COMPARISON.md).

## What is included

- A deterministic policy/evidence engine with separate evidence and assessment records.
- Policy lifecycle and publication-eligibility reporting, manual-review decisions, conflict handling, source and requirement scoping, input fingerprints, and audit exports.
- An isolated Perplexity discovery adapter. Its results remain unverified candidates and do not authorize decisions.
- Regression tests mapped to all 23 supplied findings (C1–C14 and R1–R9).
- A synthetic demo that writes `output/audit.csv`, `output/human_report.txt`, and `output/validation_run.json`.

`APPROVED` means only that the configured rules passed on the supplied records. It is not a guarantee that a claim is true or that a source is authentic.

## Automated research and human evidence review

The repository draft defines the following workflow:

```text
AUDIT MY DRAFT
      |
      v
TEXT INGESTION
      |
      v
CLAIM IDENTIFICATION
      |
      v
HUMAN CLAIM CONFIRMATION
      |
      v
SOURCE DISCOVERY
      |
      v
EVIDENCE COLLECTION
      |
      v
HUMAN EVIDENCE REVIEW
      |
      v
DETERMINISTIC ASSESSMENT
      |
      v
CLAIM AUDIT PDF
```

Human confirmation is the boundary between automated claim suggestions and the claims
included in an audit. Source-discovery output is only a candidate source list: it must
not enter the deterministic engine as evidence until a human reviewer inspects the source,
records the relevant passage or location, and accepts the evidence assessment.

This separation preserves DPP-AUDIT's deterministic engine. The engine evaluates
structured evidence and assessment records; it does not browse the web, authenticate
sources, establish truth, or replace expert review.

## Run it on Windows

Open PowerShell in this folder and run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\verify_hardening.py
.\.venv\Scripts\python.exe demo.py
Get-ChildItem output\audit.csv, output\human_report.txt, output\validation_run.json
```

The first test command prints individual tests. The hardening verifier runs the suite again, prints a C1–C14/R1–R9 coverage table, and checks the demo in a temporary directory for exactly the three named files.

## Run it on macOS or Linux

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python scripts/verify_hardening.py
python demo.py
ls output/audit.csv output/human_report.txt output/validation_run.json
```

The demo uses synthetic data and `example.invalid`; it makes no live source-verification claim. The regression suite does not make a live Perplexity request.

## Review notes and limits

- [Candidate comparison and selection](docs/CANDIDATE_COMPARISON.md)
- [Source inventory](docs/SOURCE_INVENTORY.md)
- [Hardening finding-to-test map](docs/HARDENING_MATRIX.md)
- [Unresolved limitations](docs/LIMITATIONS.md)
- [Test status for this assembled copy](TEST_RESULTS.txt)

The 1.2.0 source gap must be closed before claiming that this package incorporates a verified three-way comparison. Passing the included tests would still not establish production readiness or source authenticity.

## Local end-to-end test app (no Perplexity)

The local app connects the customer intake page, in-memory case queue, operator workbench, manual evidence assessments, and the deterministic engine. It does not import or call the Perplexity adapter.

Start it from the repository root:

```bash
python -m dpp_audit.local_app
```

Then open `http://127.0.0.1:8000/` for intake and `http://127.0.0.1:8000/operator.html` for the operator workbench. Submit text in intake or create a case from the operator page; manually enter source details, passage, support, and rationale for a claim; then run DPP-AUDIT. After a run, use **Download Claim Audit Report (PDF)** to export the complete case intake, claim checklist, manual evidence assessments, rule results, and limitations. The local reviewer ID is fixed by the backend and is never accepted from the browser.

The app binds only to localhost, holds cases in memory, and discards them when stopped. Customer sources and entered evidence are not fetched or authenticated; `APPROVED` only means the configured rule passed on the supplied records. The end-to-end integration test exercises intake, claim review state, manual evidence entry and review, deterministic evaluation, and PDF download with the provider disabled.

This is a local integration harness, not a secured customer service or production workflow. Claim extraction is heuristic and the workbench's fixed local reviewer identity is not real operator authentication. PDF/DOCX/ZIP intake extraction, automated source discovery, durable storage, report delivery, and public deployment are not implemented in this prototype. Source candidates and submitted leads must therefore remain outside the deterministic assessment until a real human review process has authenticated and examined them. See the [MVP handoff specification](docs/BACKEDCLAIMS_MVP_SPEC.md) for the intended product boundaries.

The topic generator remains a prompt template only. The claim colors indicate subject type, not truth or writing quality. On Windows, start the same local app with `py -3.12 -m dpp_audit.local_app`.

## Hosted review workflow (implementation pilot)

The separate FastAPI app in `dpp_audit.web_app` adds SQLite-backed intake, required
storage/review consent, optional contact email, operator HTTP Basic authentication,
claim confirmation/exclusion, human-entered evidence review, deterministic assessment,
authenticated PDF download, and optional operator-triggered Perplexity source discovery.
It reuses the existing claim extractor, report renderer, source-discovery adapter, and
engine; it does not change the engine's deterministic evaluation rules. Discovery is
available only when `PERPLEXITY_API_KEY` is configured, the customer separately consented
to external processing, and the operator confirmed the claim. Only the confirmed claim
text is sent. Each claim can trigger at most one provider request, with no automatic
retries, at most five returned candidates, and a 600-token response limit. Provider
usage may still incur charges.

Search results are persisted as unverified source candidates, never as evidence. The
service does not fetch or crawl candidate pages; the operator must inspect a source and
manually record its passage, quality, support assessment, and rationale before the
deterministic engine can use it. This remains a service implementation pilot, not a
claim that the hosted service is deployed or fully production-ready. Document extraction,
email delivery, and automated evidence collection are not implemented.

Run locally with configured operator credentials:

```bash
cp .env.example .env
python -c "from dpp_audit.auth import hash_password; print(hash_password('choose-a-strong-password'))"
# Put the printed hash in .env as OPERATOR_PASSWORD_HASH; replace all sample settings.
uvicorn dpp_audit.web_app:app --host 127.0.0.1 --port 8000
```

The customer intake is at `/`; the operator workbench at `/operator.html` prompts for
the configured username and password. Set `ALLOWED_HOSTS` to the exact hostnames used
in deployment. To enable source discovery, set `PERPLEXITY_API_KEY`; leave it blank to
disable provider calls. Discovery is explicitly triggered from a confirmed claim in the
operator workbench and requires the customer's separate external-provider consent. The
service defaults to a 90-day retention window and purges expired
cases when it starts; `DELETE /api/audits/{case_id}` is available to authenticated
operators for earlier deletion. SQLite files must be backed up and protected as customer
data. For a container, build with `docker build -t dpp-audit .` and run with a persistent
volume mounted at `/data`, plus the environment variables from `.env`.

**Before real customer use:** terminate TLS at a trusted proxy, restrict network access
to the operator interface, use a managed secrets store and encrypted persistent storage,
test backup/restore and deletion, define a reviewed privacy/consent policy, configure
monitoring and incident response, and review legal/data-protection obligations. The
included in-process rate limiter is not shared across workers or replicas, and the
single configured operator credential is a pilot control—not multi-user identity,
roles, or production-grade account management.
