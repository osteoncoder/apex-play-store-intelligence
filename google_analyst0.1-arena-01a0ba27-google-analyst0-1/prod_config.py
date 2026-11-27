#!/usr/bin/env python3
"""Environment-driven production settings. No secrets are hardcoded."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


_load_dotenv()


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


APEX_ENV = env("APEX_ENV", "development").lower() or "development"
IS_PROD = APEX_ENV in ("production", "prod")
COOKIE_SECURE = env("COOKIE_SECURE", "true" if IS_PROD else "false").lower() in ("1", "true", "yes")
CORS_ORIGINS = [o.strip() for o in env("CORS_ORIGINS").split(",") if o.strip()]
ALLOWED_HOSTS = [h.strip() for h in env("ALLOWED_HOSTS", "*").split(",") if h.strip()]
DATABASE_PATH = Path(env("DATABASE_PATH") or str(ROOT / "data" / "workspace.db"))
UPLOAD_DIR = Path(env("UPLOAD_DIR") or str(ROOT / "data" / "uploads"))
PORT = int(env("PORT", "8000") or "8000")
DATABASE_URL = env("DATABASE_URL")  # reserved for PostgreSQL; SQLite is the shipped store
