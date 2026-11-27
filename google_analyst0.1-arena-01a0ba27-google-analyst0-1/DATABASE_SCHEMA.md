# Database schema

Engine: **SQLite** file `DATABASE_PATH` (default `data/workspace.db`). Foreign keys on. Passwords: PBKDF2-HMAC-SHA256, 210000 rounds, per-user salt. Session tokens stored as SHA-256 hashes only.

| Table | Purpose |
|---|---|
| users | email unique, name, password_hash, theme, export_pref, notif_pref, selected_dataset_id |
| sessions | token_hash PK, user_id, expires_at |
| watchlist | (user_id, app_id) |
| predictions | history rows (inputs_json, output_json) |
| dashboard_prefs | layout_json per user |
| datasets | upload metadata + paths (not the APEX default catalog) |
| alerts | rule_json |
| notifications | fingerprint de-dupe |
| saved_reports | last preview specs |

Indexes: notifications(user_id, created_at), predictions(user_id, created_at), sessions(user_id), sessions(expires_at), datasets(user_id).

The Play catalog itself is **not** in SQLite; it is `data/apps.json` in RAM.

PostgreSQL: `DATABASE_URL` is documented for a future port. It is not used at runtime yet.
