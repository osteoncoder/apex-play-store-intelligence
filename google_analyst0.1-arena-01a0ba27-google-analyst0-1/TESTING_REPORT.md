# Testing report

Commands (from repo root, venv active):

```
node tests/smoke_frontend.js
python tests/test_phase4.py
python tests/test_phase5.py
```

| Suite | What it covers |
|---|---|
| `smoke_frontend.js` | KPI/charts from real apps.json; ML forms; 422 field:reason; file:// bundle |
| `test_phase4.py` | Auth, reports PDF, CSV upload/clean, alerts disclaimer, existing predict + insights |
| `test_phase5.py` | Health, static secret paths 404, authz, invalid prediction, pagination, metrics artifact |

Statuses after the Phase 5 implementation pass are recorded in the completion checklist in chat (run at the time of that commit/session). Re-run locally after pulls.

Not automated: visual Plotly across every viewport, cloud HTTPS cookie `Secure` on a real domain, PostgreSQL (not implemented).
