# API documentation

Base URL: same origin as the UI, or `APEX_API_BASE`. JSON unless noted. Session cookie `apex_session` (HttpOnly). Interactive schema: `/api/docs`.

## Public

| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | Models loaded, env name, catalog row count |
| GET | `/api/metrics` | Stored `metrics.json` |
| POST | `/api/predict/rating` | Body: category, size_mb, price, reviews |
| POST | `/api/predict/tier` | Body: category, size_mb, price |
| GET | `/api/apps` | Paginated; filters q, category, rating_*, installs_*, type |
| GET | `/api/apps/search` | Typeahead |
| GET | `/api/apps/compare?ids=` | 2–5 ids |
| GET | `/api/apps/{app_id}` | Detail |
| GET | `/api/categories` | Ranking |
| GET | `/api/categories/detail?name=` | |
| GET | `/api/market` | |
| GET | `/api/insights` | Last rule run |
| POST | `/api/insights/generate` | |
| GET | `/api/explain/global` | Optional `?permutation=true` |
| POST | `/api/explain/rating` / `tier` | |
| GET | `/api/models/compare` | From stored metrics |
| GET | `/api/anomalies` | `type`, page |
| GET | `/api/workspace` | User or null + active dataset |
| POST | `/api/auth/register` | name, email, password, confirm_password |
| POST | `/api/auth/login` | |
| POST | `/api/auth/logout` | |
| POST | `/api/reports/preview` | Measured catalog payload |
| POST | `/api/reports/download?fmt=pdf\|xlsx\|csv` | File stream |

## Cookie-protected (401 without session)

`/api/auth/me`, `PATCH /api/auth/profile`, `POST /api/auth/password`, watchlist, history, dashboard layout, datasets, alerts, notifications, saved reports.

Validation errors are HTTP 422 with FastAPI `detail`. Missing artifacts: 503. Unknown apps: 404.
