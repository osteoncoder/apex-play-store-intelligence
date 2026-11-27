# APEX deployment

This app is a **single FastAPI process** that serves the UI (`index.html` and assets) and `/api/*`. The recommended production shape is one Python web service with **persistent disk** for SQLite and uploads.

Deployment to a public host is **PENDING** until you attach a cloud account. The files below are ready; they do not publish anything by themselves.

## Why not Vercel-only?

Vercel is a good static host, but APEX inference, reports, uploads, and accounts run in Python. Host FastAPI on Render, Fly.io, Railway, or a VM. Optionally put the static files on Vercel and set `window.APEX_API_BASE` in `config.js` plus `CORS_ORIGINS` on the API.

## Do not use SQLite on ephemeral disks

Render/Fly local filesystem is wiped on restart unless you mount a volume. Set:

```
DATABASE_PATH=/var/data/workspace.db
UPLOAD_DIR=/var/data/uploads
COOKIE_SECURE=true
APEX_ENV=production
```

PostgreSQL (`DATABASE_URL`) is **reserved, not wired**. Moving accounts to Postgres is future work.

## Manual Render steps

1. Push the repo (without `.env`).
2. New Web Service, Python, build `pip install -r requirements.txt`.
3. Start: `uvicorn app:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers`
4. Add a persistent disk at `/var/data`.
5. Set the env vars from `.env.example`.
6. Open `https://YOUR-HOST/api/health` and confirm `"ok": true`.
7. Sign in at `/` and exercise Explorer, Predictor, and Reports.

Use **one worker**: the catalog and Isolation Forest live in process memory.

## Docker (local production-like)

```bash
docker build -t apex .
docker run --rm -p 8000:8000 -e APEX_ENV=production -e COOKIE_SECURE=false -v apexdata:/app/data apex
```

`COOKIE_SECURE=false` is required on plain HTTP localhost.

## Split frontend

1. Host `index.html`, CSS, JS, and `data/apps.json` / `apps_bundle.js` on a static CDN.
2. Set `window.APEX_API_BASE = "https://api.example.com";` in `config.js`.
3. Set `CORS_ORIGINS=https://ui.example.com` on the API.
4. Cookies need the API and UI on a shared parent domain, or keep same-origin (recommended).
