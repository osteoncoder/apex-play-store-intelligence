# APEX — Play Store Intelligence

## 1. Project introduction

APEX is a Play Store analytics workspace: a cleaned listing snapshot, interactive charts, two scikit-learn models, rule-based insights, reports, and optional user accounts. It is a **static snapshot product**, not a live Play Store monitor.

## 2. Problem statement

Play listing dumps are messy (install bands, missing ratings, shifted rows). Teams need honest aggregates and models that do **not** invent revenue, geography, or time series the file does not contain.

## 3. Project objectives

- Clean one documented pipeline (`clean.py`) and show only measured values.
- Serve rating regression (M1) and install-tier classification (M2) from saved pipelines.
- Provide explorer, comparison, category/market views, anomalies, reports, and a personal workspace.
- Keep the default 40k catalog unless a signed-in user explicitly activates an upload.

## 4. Key features

Overview (customizable), App Explorer, comparison, category and market analysis, AI Insights (Pandas rules), Rating Predictor, Install Classifier, Model Performance, Anomaly Detection, prediction history, watchlist, report builder, data management, authentication, alert center, settings, About.

## 5. Technology stack

HTML, CSS, JavaScript, Plotly.js · Python, FastAPI, Pandas, NumPy, scikit-learn, joblib · SQLite (accounts) · reportlab / openpyxl (exports).

## 6. Project architecture

One FastAPI process serves the UI and `/api/*`. The catalog loads once into memory. M1/M2 load once from `ml/artifacts/`. Isolation Forest fits once on the active catalog. Accounts use HttpOnly cookies and PBKDF2 hashes in SQLite. See `SYSTEM_ARCHITECTURE.md`.

## 7. Folder structure

```
index.html, style.css, app.js, charts.js, data.js, ml_dashboard.js, workspace.js, config.js
app.py, catalog.py, clean.py, intel.py, ml_phase3.py, workspace_db.py, workspace_api.py, reports_builder.py, prod_config.py
train_models.py, fetch_dataset.py, browser_export.py
data/                 # sample CSV, apps.json, cleaning_report.json (uploads + workspace.db gitignored)
ml/artifacts/         # fitted pipelines + metrics.json
tests/                # Node smoke + Python API checks
```

## 8. Installation

```bash
python -m venv .venv
# Windows:
.\.venv\Scripts\pip install -r requirements.txt
# Unix:
.venv/bin/pip install -r requirements.txt
```

## 9. Environment setup

Copy `.env.example` to `.env`. Placeholders only — never commit `.env`. Defaults work for local development without a file.

## 10. Backend startup

```bash
.\.venv\Scripts\python.exe clean.py          # if apps.json is missing
.\.venv\Scripts\python.exe train_models.py   # if ml/artifacts are missing
.\.venv\Scripts\python.exe app.py            # http://localhost:8000
```

Production-style: `uvicorn app:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers`

## 11. Frontend startup

Open the same origin as FastAPI (`http://localhost:8000`). No npm build. For a split host, set `window.APEX_API_BASE` in `config.js`.

## 12. Dataset information

Primary source: MIT-licensed [gauthamp10/Google-Playstore-Dataset](https://github.com/gauthamp10/Google-Playstore-Dataset) (June 2021, 2,312,944 apps). The repo default is a **40,000-row stratified sample** (`data/playstore_sample.csv`). Cleaning report (sample): 40,000 cleaned rows; 17,582 missing ratings; 107 missing installs; 1,576 missing size; 39,303 free / 697 paid.

**Installs are band lower bounds, not exact downloads.**

## 13. Machine learning

| Model | Task | Selected algorithm | Test (from `metrics.json`) |
|---|---|---|---|
| M1 | Rating regression | Gradient Boosting | MAE ≈ 0.503, RMSE ≈ 0.661, R² ≈ 0.051 |
| M2 (primary) | Install tier, **no reviews** | Decision Tree | Accuracy ≈ 0.656, macro-F1 ≈ 0.311 |

M1 features: category, size_mb, price, price_is_positive, log1p(reviews). **Installs are not an M1 input.** Weak R² is reported honestly. No prediction intervals. No SHAP dependency.

## 14. API documentation

See `API_DOCUMENTATION.md` and interactive `/api/docs` when the server is running.

## 15. Testing

```bash
node tests/smoke_frontend.js
.\.venv\Scripts\python.exe tests\test_phase4.py
.\.venv\Scripts\python.exe tests\test_phase5.py
```

Optional: `pip install -r requirements-dev.txt` then `pytest tests/test_phase4.py tests/test_phase5.py`.

## 16. Deployment

See `DEPLOYMENT.md`. Cloud publish is **not verified** in this environment (no hosting account). Do not put SQLite on ephemeral storage.

## 17. Known limitations

Snapshot data (not live). Sample vs full-scale shift. Weak rating R². M2 accuracy below a majority dummy; selection used macro-F1. Anomalies ≠ fraud. Alerts are batch on the loaded frame. User uploads do not retrain M1/M2. Light theme restyles chrome; Plotly traces remain dark-plot by default.

## 18. Future scope

PostgreSQL accounts, optional full-catalog training, SHAP if added as a declared dependency, live feeds only with a real updater.
