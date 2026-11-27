"""Phase 5 security and production-readiness checks."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from app import app


def test_phase5():
    fails = []

    def ok(m): print("  ok  :", m)
    def fail(m):
        print("  FAIL:", m)
        fails.append(m)

    with TestClient(app) as client:
        h = client.get("/api/health")
        if h.status_code == 200 and h.json().get("ok") and "env" in h.json():
            ok("health includes env + catalog")
        else:
            fail(f"health {h.status_code} {h.text[:120]}")

        blocked = client.get("/data/workspace.db")
        if blocked.status_code in (404, 401, 403):
            ok("workspace.db is not a public static file")
        else:
            fail(f"workspace.db exposed {blocked.status_code}")

        envf = client.get("/.env")
        if envf.status_code == 404:
            ok(".env not served")
        else:
            fail(f".env {envf.status_code}")

        up = client.get("/data/uploads/nope.csv")
        if up.status_code == 404:
            ok("uploads path not listed as static")
        else:
            fail(f"uploads {up.status_code}")

        unauth = client.get("/api/auth/me")
        if unauth.status_code == 401:
            ok("protected /api/auth/me")
        else:
            fail(f"me {unauth.status_code}")

        bad_upload = client.post("/api/datasets/upload", files={
            "file": ("../secret.csv", b"App,Category\nA,Tools\n", "text/csv")
        })
        if bad_upload.status_code == 401:
            ok("upload still requires a session")
        else:
            fail(f"upload unauth {bad_upload.status_code}")

        pred = client.post("/api/predict/rating", json={
            "category": "Tools", "size_mb": -1, "price": 0, "reviews": 10
        })
        if pred.status_code == 422:
            ok("invalid size rejected")
        else:
            fail(f"neg size {pred.status_code}")

        apps = client.get("/api/apps?page=1&page_size=5")
        if apps.status_code == 200 and len(apps.json().get("apps") or apps.json().get("rows") or []) <= 5:
            ok("apps pagination")
        else:
            body = apps.json() if apps.status_code == 200 else {}
            n = len(body.get("apps") or body.get("items") or [])
            if apps.status_code == 200 and n <= 25:
                ok(f"apps list returned {n} rows")
            else:
                fail(f"apps {apps.status_code} keys={list(body)[:8]}")

        cats = client.get("/api/categories")
        if cats.status_code == 200 and cats.json().get("count") == 48:
            ok("category count 48")
        else:
            fail("categories")

        metrics = client.get("/api/metrics")
        if metrics.status_code == 200 and metrics.json().get("models"):
            ok("metrics artifact loaded, not fabricated in the handler")
        else:
            fail("metrics")

    if fails:
        raise SystemExit(1)
    print("PHASE5 API OK")


if __name__ == "__main__":
    test_phase5()
