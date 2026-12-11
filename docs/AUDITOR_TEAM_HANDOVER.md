# AUditor — Team Handover

One-page orientation for new team members. Details live in the linked documents; you should not need the
development history to get started.

> AUditor is a **human-in-the-loop decision-support prototype**. It never makes or executes an investment
> decision. All current data is **synthetic** (`Synthetic Aero Optics Ltd (DEMO)`); nothing here proves
> real-world extraction accuracy or AU Bank policy compliance.

## 1. Where things are

| Item | Value |
|---|---|
| Repository (private) | https://github.com/debugat2am/auditor |
| Branch with the AUditor implementation | `feat/auditor-migration` (`main` is the older TraceNote baseline) |
| Hosted demo — frontend | https://auditor-frontend-production-6c622054.up.railway.app |
| Hosted demo — backend health | https://auditor-backend-production-c70c7499.up.railway.app/api/health |
| API docs | https://auditor-backend-production-c70c7499.up.railway.app/docs |

**Repository access:** the repository is private. Ask the owner (`debugat2am`) to add your GitHub username as a
collaborator, then `git clone https://github.com/debugat2am/auditor.git && git checkout feat/auditor-migration`.

**Demo access:** no login or credentials. The hosted demo runs with a server-side demo identity
(`analyst_default`), so anyone with the URL can use it — use synthetic data only, never real or confidential
documents.

## 2. What is implemented

- Case management and a document vault (PDF, images, CSV, TXT, XLSX) with SHA-256 de-duplication and
  confidentiality tiers; internal/restricted documents are never sent to an external LLM.
- Extraction into a 70-field catalogue (8 domains) with citations: document, PDF page, printed page label,
  verbatim quote and an evidence crop; conflict detection and missing-field exceptions; re-OCR; reviewer
  overrides with mandatory reasons.
- Deterministic financial engine (Python `Decimal`, no LLM math) with input lineage and Excel cell references.
- 8 **provisional** policy rules with 4-state results; deal-level clearance status and blockers.
- Versioned bid scenarios; approval is a separate, audit-logged human action and is blocked while any rule is
  provisional, a CRITICAL exception is open or a gate fails.
- Export bundle per run: 10-tab IPO Working `.xlsx`, 10-section IC Note `.docx` + `.pdf`, Exception Report
  `.xlsx` + `.pdf`, Audit Trail `.csv` + `.json`, with Number-Lock, Excel parity and measured DOCX/PDF
  navigation checks.
- Fail-closed authorization (roles, masked viewer). **Not** authentication.
- Office integration: Excel/Word COM on Windows; LibreOffice + UNO on Linux/Docker/Railway.

## 3. What is tested

| Suite | Result |
|---|---|
| Backend, Windows (COM) | 126 passed, 4 skipped |
| Backend, Linux Docker (LibreOffice) | 129 passed, 1 skipped |
| Frontend | 15/15 Vitest; production build OK |
| Exports (LibreOffice and COM) | 10/10 TOC entries match bookmarks; header/footer on every page; parity passed; `sync_passed` true |
| Hosted demo | Health, CORS, demo case, citations, calculations, policy checks, exports, upload + extraction, audit trail and persistence verified |

Full details and what was *not* tested: [`AUDITOR_TEST_REPORT.md`](AUDITOR_TEST_REPORT.md).

## 4. How to run it

- Local (backend + frontend), Docker, environment variables and tests: [`../README.md`](../README.md) §6–§9.
- Deployment and redeployment: [`AUDITOR_DEPLOYMENT.md`](AUDITOR_DEPLOYMENT.md).
- Quick check: `curl <backend>/api/health` → HTTP 200 with `"app_name": "AUditor"`.

## 5. Demo script (about 5 minutes)

1. Open the frontend → **Open Synthetic Demo** (Synthetic Aero Optics Ltd (DEMO)).
2. Extraction & Evidence: click a field to see its quote, page and evidence crop; note the CRITICAL
   missing-field exceptions.
3. Policy Checks: PC-02 (minimum post-issue market cap) **FAILS** → status `BLOCKED_POLICY_FAIL`. This is the
   intended demonstration of a blocking gate; all rules show as provisional.
4. Scenarios: create or fork a bid scenario; approval is refused while the gates block.
5. Reports & Exports: generate the bundle and open the IC Note PDF (contents page with page numbers,
   `Page i of N` footer) and the workbook.
6. Audit Trail: every step above is recorded.

## 6. What remains incomplete

| Area | Status |
|---|---|
| Real Tonbo Imaging data | Golden benchmark 0/70 fields; 16 core UC2 source documents still outstanding |
| AU Bank Investment Policy | The 13-page policy has not been provided or verified; all 8 rules provisional (OQ-01…07) |
| AU Bank templates | Workbook and IC Note layouts are proposals, not reconciled with AU samples (OQ-13) |
| Authentication | No login/SSO; demo identity only (OQ-15) |
| Productivity metric | Manual time baseline not measured (OQ-17) |
| SME path | No real SME fixture (OQ-14) |
| Engineering gaps | Health reports version `0.1.0-phase1`; Tesseract not detected in the image (RapidOCR used); no browser E2E automation; Railway services not yet connected to GitHub (manual step in the deployment guide) |

## 7. Needs external input (organizers / AU Bank)

- Authoritative AU Bank Investment Policy clauses (to verify or correct `PC-01`…`PC-08_10`).
- Complete Tonbo data room: 554-page RHP, newspaper price-band ads (FE, Jansatta), anchor letter, NSE files,
  rating rationale, exposure summary, Detailed Data Document, Read Me.
- AU Bank sample IPO Working Excel and sample IC Note Word file.
- Identity-provider / SSO direction for any multi-user deployment.
- LLM hosting decision (India API vs. local/VPC) before enabling any external model (OQ-16).
- A manual-process time baseline to measure time saved.

The full register is [`AUDITOR_OPEN_QUESTIONS.md`](AUDITOR_OPEN_QUESTIONS.md).

## 8. Ground rules for contributors

- Do not add real or confidential documents to the hosted demo or the repository.
- Never commit `.env`, databases, storage folders or keys (`.gitignore` excludes them).
- Keep synthetic data labelled as synthetic; do not present synthetic results as real accuracy or compliance.
- Preserve human approval and reviewer-override controls; the system must never auto-approve.
