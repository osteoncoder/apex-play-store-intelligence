#!/usr/bin/env python3
"""SQLite workspace: users, sessions, prefs, uploads, alerts. Passwords are PBKDF2."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from prod_config import DATABASE_PATH, UPLOAD_DIR  # noqa: E402

ROOT = Path(__file__).resolve().parent
DB_PATH = DATABASE_PATH
UPLOAD_ROOT = UPLOAD_DIR

_local = threading.local()
PBKDF2_ROUNDS = 210_000
SESSION_DAYS = 14
COOKIE = "apex_session"

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL COLLATE NOCASE UNIQUE,
  name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  selected_dataset_id INTEGER,
  theme TEXT DEFAULT 'dark',
  export_pref TEXT DEFAULT 'pdf',
  notif_pref TEXT DEFAULT 'on'
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watchlist (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  app_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, app_id)
);
CREATE TABLE IF NOT EXISTS predictions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  pred_type TEXT NOT NULL,
  model_id TEXT,
  inputs_json TEXT NOT NULL,
  output_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dashboard_prefs (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  layout_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS datasets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  uploaded_at TEXT NOT NULL,
  n_raw INTEGER,
  n_cleaned INTEGER,
  status TEXT NOT NULL,
  path_raw TEXT,
  path_cleaned TEXT,
  validation_json TEXT,
  report_json TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  rule_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  alert_id INTEGER REFERENCES alerts(id) ON DELETE SET NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  read_at TEXT,
  fingerprint TEXT
);
CREATE TABLE IF NOT EXISTS saved_reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  report_type TEXT NOT NULL,
  spec_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_pred_user ON predictions(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_exp ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_datasets_user ON datasets(user_id);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        conn.commit()
        _local.conn = conn
    return conn


def _row(r) -> dict | None:
    return dict(r) if r is not None else None


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return f"{salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
    except ValueError:
        return False
    got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return secrets.compare_digest(got, expected)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_user(name: str, email: str, password: str) -> dict:
    conn = connect()
    now = utcnow()
    cur = conn.execute(
        "INSERT INTO users (email, name, password_hash, created_at, updated_at) VALUES (?,?,?,?,?)",
        (email.strip().lower(), name.strip(), hash_password(password), now, now),
    )
    conn.commit()
    return get_user(cur.lastrowid)


def ensure_admin(email: str = "admin@apex.com", password: str = "9210@admin", name: str = "Admin") -> None:
    """Idempotently create the default admin account so the site owner can always
    sign in with a known password. Never modifies or removes existing accounts."""
    if get_user_by_email(email):
        return
    try:
        create_user(name, email, password)
    except sqlite3.IntegrityError:
        pass  # already present (e.g. concurrent startup)


def get_user(user_id: int) -> dict | None:
    return _row(connect().execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())


def get_user_by_email(email: str) -> dict | None:
    return _row(connect().execute(
        "SELECT * FROM users WHERE email=?", (email.strip().lower(),)
    ).fetchone())


def public_user(u: dict) -> dict:
    return {
        "id": u["id"],
        "name": u["name"],
        "email": u["email"],
        "created_at": u["created_at"],
        "selected_dataset_id": u["selected_dataset_id"],
        "theme": u["theme"] or "dark",
        "export_pref": u["export_pref"] or "pdf",
        "notif_pref": u["notif_pref"] or "on",
    }


def update_user(user_id: int, **fields) -> dict | None:
    allowed = {"name", "selected_dataset_id", "theme", "export_pref", "notif_pref", "password_hash", "updated_at"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    fields["updated_at"] = utcnow()
    sets = ", ".join(f"{k}=?" for k in fields)
    connect().execute(f"UPDATE users SET {sets} WHERE id=?", (*fields.values(), user_id))
    connect().commit()
    return get_user(user_id)


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    exp = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).replace(microsecond=0).isoformat()
    connect().execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?,?,?)",
        (hash_token(token), user_id, exp),
    )
    connect().commit()
    return token


def session_user(token: str | None) -> dict | None:
    if not token:
        return None
    row = connect().execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at >= ?",
        (hash_token(token), utcnow()),
    ).fetchone()
    return _row(row)


def delete_session(token: str | None) -> None:
    if not token:
        return
    connect().execute("DELETE FROM sessions WHERE token_hash=?", (hash_token(token),))
    connect().commit()


def watchlist_ids(user_id: int) -> list[str]:
    rows = connect().execute(
        "SELECT app_id FROM watchlist WHERE user_id=? ORDER BY created_at DESC", (user_id,)
    ).fetchall()
    return [r["app_id"] for r in rows]


def watchlist_set(user_id: int, app_id: str, on: bool) -> list[str]:
    conn = connect()
    if on:
        conn.execute(
            "INSERT OR IGNORE INTO watchlist (user_id, app_id, created_at) VALUES (?,?,?)",
            (user_id, app_id, utcnow()),
        )
    else:
        conn.execute("DELETE FROM watchlist WHERE user_id=? AND app_id=?", (user_id, app_id))
    conn.commit()
    return watchlist_ids(user_id)


def add_prediction(user_id: int, pred_type: str, model_id, inputs, output) -> dict:
    conn = connect()
    cur = conn.execute(
        "INSERT INTO predictions (user_id, created_at, pred_type, model_id, inputs_json, output_json) VALUES (?,?,?,?,?,?)",
        (user_id, utcnow(), pred_type, model_id, json.dumps(inputs), json.dumps(output)),
    )
    conn.commit()
    return get_prediction(cur.lastrowid, user_id)


def list_predictions(user_id: int) -> list[dict]:
    rows = connect().execute(
        "SELECT * FROM predictions WHERE user_id=? ORDER BY id DESC LIMIT 80", (user_id,)
    ).fetchall()
    return [_pred(r) for r in rows]


def get_prediction(pid: int, user_id: int) -> dict | None:
    r = connect().execute("SELECT * FROM predictions WHERE id=? AND user_id=?", (pid, user_id)).fetchone()
    return _pred(r) if r else None


def delete_prediction(pid: int, user_id: int) -> bool:
    cur = connect().execute("DELETE FROM predictions WHERE id=? AND user_id=?", (pid, user_id))
    connect().commit()
    return cur.rowcount > 0


def _pred(r) -> dict:
    return {
        "id": r["id"],
        "created_at": r["created_at"],
        "pred_type": r["pred_type"],
        "model_id": r["model_id"],
        "inputs": json.loads(r["inputs_json"]),
        "output": json.loads(r["output_json"]),
    }


def get_layout(user_id: int) -> dict | None:
    r = connect().execute("SELECT layout_json FROM dashboard_prefs WHERE user_id=?", (user_id,)).fetchone()
    return json.loads(r["layout_json"]) if r else None


def set_layout(user_id: int, layout: dict) -> dict:
    connect().execute(
        "INSERT INTO dashboard_prefs (user_id, layout_json) VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET layout_json=excluded.layout_json",
        (user_id, json.dumps(layout)),
    )
    connect().commit()
    return layout


def insert_dataset(user_id: int, filename: str, path_raw: str, n_raw: int, validation: dict) -> dict:
    conn = connect()
    cur = conn.execute(
        """INSERT INTO datasets (user_id, filename, uploaded_at, n_raw, n_cleaned, status, path_raw, validation_json)
           VALUES (?,?,?,?,?,?,?,?)""",
        (user_id, filename, utcnow(), n_raw, None, "uploaded", path_raw, json.dumps(validation)),
    )
    conn.commit()
    return get_dataset(cur.lastrowid, user_id)


def get_dataset(ds_id: int, user_id: int) -> dict | None:
    return _row(connect().execute(
        "SELECT * FROM datasets WHERE id=? AND user_id=?", (ds_id, user_id)
    ).fetchone())


def list_datasets(user_id: int) -> list[dict]:
    return [_row(r) for r in connect().execute(
        "SELECT * FROM datasets WHERE user_id=? ORDER BY id DESC", (user_id,)
    ).fetchall()]


def update_dataset(ds_id: int, user_id: int, **fields) -> dict | None:
    allowed = {"n_cleaned", "status", "path_cleaned", "validation_json", "report_json"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields:
        return get_dataset(ds_id, user_id)
    sets = ", ".join(f"{k}=?" for k in fields)
    connect().execute(f"UPDATE datasets SET {sets} WHERE id=? AND user_id=?", (*fields.values(), ds_id, user_id))
    connect().commit()
    return get_dataset(ds_id, user_id)


def delete_dataset(ds_id: int, user_id: int) -> dict | None:
    rec = get_dataset(ds_id, user_id)
    if not rec:
        return None
    connect().execute("DELETE FROM datasets WHERE id=? AND user_id=?", (ds_id, user_id))
    u = get_user(user_id)
    if u and u["selected_dataset_id"] == ds_id:
        connect().execute("UPDATE users SET selected_dataset_id=NULL WHERE id=?", (user_id,))
    connect().commit()
    return rec


def list_alerts(user_id: int) -> list[dict]:
    rows = connect().execute("SELECT * FROM alerts WHERE user_id=? ORDER BY id DESC", (user_id,)).fetchall()
    return [_alert(r) for r in rows]


def get_alert(aid: int, user_id: int) -> dict | None:
    r = connect().execute("SELECT * FROM alerts WHERE id=? AND user_id=?", (aid, user_id)).fetchone()
    return _alert(r) if r else None


def _alert(r) -> dict:
    return {
        "id": r["id"],
        "name": r["name"],
        "enabled": bool(r["enabled"]),
        "rule": json.loads(r["rule_json"]),
        "created_at": r["created_at"],
    }


def save_alert(user_id: int, name: str, rule: dict, enabled: bool = True, alert_id: int | None = None) -> dict:
    conn = connect()
    if alert_id:
        conn.execute(
            "UPDATE alerts SET name=?, rule_json=?, enabled=? WHERE id=? AND user_id=?",
            (name, json.dumps(rule), 1 if enabled else 0, alert_id, user_id),
        )
        conn.commit()
        return get_alert(alert_id, user_id)
    cur = conn.execute(
        "INSERT INTO alerts (user_id, name, enabled, rule_json, created_at) VALUES (?,?,?,?,?)",
        (user_id, name, 1 if enabled else 0, json.dumps(rule), utcnow()),
    )
    conn.commit()
    return get_alert(cur.lastrowid, user_id)


def delete_alert(aid: int, user_id: int) -> bool:
    cur = connect().execute("DELETE FROM alerts WHERE id=? AND user_id=?", (aid, user_id))
    connect().commit()
    return cur.rowcount > 0


def add_notification(user_id: int, title: str, body: str, alert_id=None, fingerprint=None) -> dict | None:
    conn = connect()
    if fingerprint:
        exists = conn.execute(
            "SELECT id FROM notifications WHERE user_id=? AND fingerprint=?",
            (user_id, fingerprint),
        ).fetchone()
        if exists:
            return None
    cur = conn.execute(
        "INSERT INTO notifications (user_id, alert_id, title, body, created_at, fingerprint) VALUES (?,?,?,?,?,?)",
        (user_id, alert_id, title, body, utcnow(), fingerprint),
    )
    conn.commit()
    return get_notification(cur.lastrowid, user_id)


def get_notification(nid: int, user_id: int) -> dict | None:
    r = connect().execute("SELECT * FROM notifications WHERE id=? AND user_id=?", (nid, user_id)).fetchone()
    return _notif(r) if r else None


def list_notifications(user_id: int, limit: int = 40) -> list[dict]:
    rows = connect().execute(
        "SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return [_notif(r) for r in rows]


def unread_count(user_id: int) -> int:
    r = connect().execute(
        "SELECT COUNT(*) AS n FROM notifications WHERE user_id=? AND read_at IS NULL", (user_id,)
    ).fetchone()
    return int(r["n"])


def mark_read(nid: int, user_id: int) -> bool:
    cur = connect().execute(
        "UPDATE notifications SET read_at=? WHERE id=? AND user_id=? AND read_at IS NULL",
        (utcnow(), nid, user_id),
    )
    connect().commit()
    return cur.rowcount > 0


def _notif(r) -> dict:
    return {
        "id": r["id"],
        "alert_id": r["alert_id"],
        "title": r["title"],
        "body": r["body"],
        "created_at": r["created_at"],
        "read": r["read_at"] is not None,
    }


def save_report_spec(user_id: int, title: str, report_type: str, spec: dict) -> dict:
    conn = connect()
    cur = conn.execute(
        "INSERT INTO saved_reports (user_id, title, report_type, spec_json, created_at) VALUES (?,?,?,?,?)",
        (user_id, title, report_type, json.dumps(spec), utcnow()),
    )
    conn.commit()
    r = conn.execute("SELECT * FROM saved_reports WHERE id=?", (cur.lastrowid,)).fetchone()
    return {"id": r["id"], "title": r["title"], "report_type": r["report_type"],
            "spec": json.loads(r["spec_json"]), "created_at": r["created_at"]}


def list_saved_reports(user_id: int) -> list[dict]:
    rows = connect().execute(
        "SELECT * FROM saved_reports WHERE user_id=? ORDER BY id DESC LIMIT 40", (user_id,)
    ).fetchall()
    return [{"id": r["id"], "title": r["title"], "report_type": r["report_type"],
             "spec": json.loads(r["spec_json"]), "created_at": r["created_at"]} for r in rows]
