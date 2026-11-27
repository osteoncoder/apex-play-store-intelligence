# Security report

## In place

- Passwords hashed with PBKDF2 (not plaintext, not in localStorage).
- Session token only in an HttpOnly `SameSite=lax` cookie; DB stores SHA-256(token).
- `COOKIE_SECURE` from env (on in production).
- Authz: dataset/watchlist/history/alerts scoped by `user_id`.
- Parameterized SQL via sqlite3 placeholders.
- XSS: UI escapes with `esc()` for dynamic HTML.
- Uploads: CSV suffix, 12 MB cap, 20k row cap, filename sanitized, stored under `uploads/{user_id}/`.
- Static server blocks dot-paths, `.env`, `*.db`, `data/uploads`.
- CORS only if `CORS_ORIGINS` is set (credentials-aware).
- TrustedHost in production when `ALLOWED_HOSTS` is not `*`.
- `.env` gitignored; `.env.example` has placeholders only.

## Residual risk

- Default local `COOKIE_SECURE=false` (HTTP).
- Split-host cookies need a shared domain (same-origin recommended).
- SQLite file permissions depend on the host OS.
- Plotly/CDN scripts are third-party.
- No account lockout / MFA.
- OpenAPI at `/api/docs` describes public routes (no hidden admin).
