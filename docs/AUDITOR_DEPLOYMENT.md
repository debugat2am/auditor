# AUditor — Deployment Guide

How AUditor is deployed and how to redeploy it. Synthetic demo data only; no secrets are required.

## 1. Current hosted demo (Railway)

| Item | Value |
|---|---|
| Railway project | `auditor` (separate from the older `tracenote` project) |
| Environment | `production` |
| Frontend service | `auditor-frontend` — https://auditor-frontend-production-6c622054.up.railway.app |
| Backend service | `auditor-backend` — https://auditor-backend-production-c70c7499.up.railway.app |
| Health check | https://auditor-backend-production-c70c7499.up.railway.app/api/health |
| API docs | https://auditor-backend-production-c70c7499.up.railway.app/docs |
| Persistent volume | `auditor-backend-volume` mounted at `/data` on `auditor-backend` only |
| Deployed code | commit `f3e904c` of `feat/auditor-migration` (uploaded with `railway up` from a clean `git archive` export) |

**Not connected to GitHub yet.** The Railway account has no GitHub authorization, so the services were
deployed by CLI upload and do **not** redeploy automatically on push. See §4 to connect them.

The older Railway project `tracenote` (services `tracenote-backend` / `tracenote-frontend`, volume
`tracenote-backend-volume` at `/data`) is separate and was not modified.

## 2. Service configuration

### Backend (`backend/`)
- Build: `backend/Dockerfile` (`python:3.12-slim`, LibreOffice Calc/Writer, `python3-uno`, fonts, OCR
  libraries). `backend/railway.toml` sets the Dockerfile builder and health check `/api/health`.
- Start: `uvicorn app.main:app --host 0.0.0.0 --port ${PORT}` (from the Dockerfile).
- Volume: mount a persistent volume at `/data`. With `DATABASE_URL` / `STORAGE_ROOT` unset, the app uses
  `/data/storage/tracenote.db` and `/data/storage/` automatically (`RAILWAY_VOLUME_MOUNT_PATH`).
- Variables (no secrets):

| Variable | Value used on the demo | Notes |
|---|---|---|
| `APP_ENV` | `production` | |
| `OFFICE_BACKEND` | `libreoffice` | |
| `OCR_BACKEND` | `auto` | RapidOCR is selected |
| `LLM_PROVIDER` | `offline` | No external LLM calls; `GEMINI_API_KEY` is not set |
| `CORS_ORIGINS` | `https://auditor-frontend-production-6c622054.up.railway.app` | Must equal the frontend origin exactly |
| `AUDITOR_PRINCIPAL_USER_ID` | `analyst_default` | Makes the demo writable (see the warning below) |

> **Warning — demo identity, not authentication.** `AUDITOR_PRINCIPAL_USER_ID=analyst_default` gives
> **every visitor** of the URL the seeded ANALYST identity (upload, extract, scenarios, overrides, exports).
> There is no login. This is acceptable only for synthetic data. To make the demo read-only, delete the
> variable; to restrict access, put the services behind an identity provider (OQ-15).

### Frontend (`frontend/`)
- Build: `frontend/Dockerfile` (Node 22 `npm ci && npm run build` → Nginx serving `dist/` on `$PORT`
  with SPA fallback). `frontend/railway.toml` sets the health check `/`.
- Variable: `VITE_API_BASE_URL=https://auditor-backend-production-c70c7499.up.railway.app`. It is baked
  in at **build time**, so redeploy the frontend after changing it.

## 3. Redeploying from the command line

Always pass project, environment and service explicitly so a command can never reach another service.
Deploy from a clean export of a pushed commit, not from a working copy with untracked files:

```bash
git archive <commit> | tar -x -C /tmp/auditor_deploy
cd /tmp/auditor_deploy/backend
railway up -p <auditor-project-id> -e production -s auditor-backend --ci
cd ../frontend
railway up -p <auditor-project-id> -e production -s auditor-frontend --ci
```

The project ID is shown by `railway list` / the Railway dashboard (project `auditor`).

## 4. Connecting the services to GitHub (manual, one-time)

1. In Railway → Account Settings → GitHub, authorize the Railway GitHub app for the private repository
   `debugat2am/auditor`.
2. For `auditor-backend`: Settings → Source → connect repo `debugat2am/auditor`, branch
   `feat/auditor-migration`, root directory `/backend`.
3. For `auditor-frontend`: same repo and branch, root directory `/frontend`.
4. Keep the variables and the volume as they are. Pushes to the branch then redeploy automatically.

## 5. Verifying a deployment

```bash
curl https://<backend>/api/health          # 200; "app_name": "AUditor"; office.libreoffice.uno_toc_refresh_available: true
curl -I https://<frontend>/                # 200
curl -s -o /dev/null -w "%{http_code}" -X OPTIONS https://<backend>/api/cases \
  -H "Origin: https://<frontend>" -H "Access-Control-Request-Method: POST"   # 200 with allow-origin = frontend
```

Then, in the UI: Open Synthetic Demo → Reports & Exports → Generate. The export summary must show
`toc_updated`, `headers_footers_updated` and `sync_passed` = true and parity passed.

## 6. Local Docker

```bash
docker compose up --build      # backend :8000, frontend :5173 (built with VITE_API_BASE_URL=http://127.0.0.1:8000)
```

Compose reads `.env.example`; add `AUDITOR_PRINCIPAL_USER_ID=analyst_default` to the backend environment for
a writable local demo.

## 7. Data and backups

- All demo data lives on the backend volume (`/data/storage`): the SQLite database, uploads, page renders,
  crops and exports. Back it up before destructive changes.
- Never point a new service at the `tracenote-backend-volume`; it belongs to the older deployment.
