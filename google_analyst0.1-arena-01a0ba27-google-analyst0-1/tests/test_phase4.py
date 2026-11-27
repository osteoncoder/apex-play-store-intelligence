"""Phase 4 API checks — real catalog, real hashing, no fabricated metrics."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from app import app


def test_phase4():
    failures = []

    def ok(msg):
        print("  ok  :", msg)

    def fail(msg):
        print("  FAIL:", msg)
        failures.append(msg)

    with TestClient(app) as client:
        h = client.get("/api/health")
        if h.status_code == 200 and h.json().get("ok"):
            ok("health")
        else:
            fail(f"health {h.status_code}")

        cats = client.get("/api/categories")
        if cats.status_code == 200 and cats.json().get("count", 0) >= 10:
            ok(f"categories still {cats.json()['count']}")
        else:
            fail(f"categories {cats.status_code}")

        ws = client.get("/api/workspace")
        if ws.status_code == 200 and ws.json().get("user") is None and ws.json()["dataset"]["is_default"]:
            ok("guest workspace uses APEX default")
        else:
            fail("guest workspace")

        prev = client.post("/api/reports/preview", json={"report_type": "overall", "title": "Test overall"})
        if prev.status_code == 200:
            rep = prev.json()["report"]
            if isinstance(rep["kpis"].get("n_apps"), int) and rep["kpis"]["n_apps"] > 0:
                ok(f"overall preview n_apps={rep['kpis']['n_apps']}")
            else:
                fail("preview kpis missing")
            if "band lower bounds" in " ".join(rep.get("limitations") or []).lower() or any("band" in x.lower() for x in rep.get("limitations") or []):
                ok("report limitations mention install bands")
            else:
                fail("limitations weak")
        else:
            fail(f"preview {prev.status_code} {prev.text[:200]}")

        bad = client.post("/api/reports/preview", json={"report_type": "not-a-type"})
        if bad.status_code == 422:
            ok("invalid report type 422")
        else:
            fail(f"invalid type {bad.status_code}")

        pdf = client.post("/api/reports/download?fmt=pdf", json={"report_type": "overall"})
        if pdf.status_code == 200 and pdf.content[:4] == b"%PDF":
            ok(f"pdf download {len(pdf.content)} bytes")
        else:
            fail(f"pdf {pdf.status_code}")

        csv = client.post("/api/reports/download?fmt=csv", json={"report_type": "overall"})
        if csv.status_code == 200 and b"APEX report" in csv.content:
            ok("csv download")
        else:
            fail(f"csv {csv.status_code}")

        up = client.post("/api/datasets/upload", files={"file": ("x.csv", b"App,Category\nA,Tools\n", "text/csv")})
        if up.status_code == 401:
            ok("upload requires auth")
        else:
            fail(f"upload unauth {up.status_code}")

        email = "phase4.tester@example.com"
        client.post("/api/auth/logout")
        # unique-ish: reuse if exists
        reg = client.post("/api/auth/register", json={
            "name": "Phase Four", "email": email, "password": "correcthorsebatterystaple",
            "confirm_password": "correcthorsebatterystaple",
        })
        if reg.status_code in (200, 409):
            if reg.status_code == 409:
                lg = client.post("/api/auth/login", json={"email": email, "password": "correcthorsebatterystaple"})
                if lg.status_code != 200:
                    fail(f"login {lg.status_code} {lg.text[:160]}")
                else:
                    ok("login existing tester")
            else:
                if "password" in json.dumps(reg.json()):
                    fail("register leaked password")
                else:
                    ok("register")
        else:
            fail(f"register {reg.status_code} {reg.text[:200]}")

        me = client.get("/api/auth/me")
        if me.status_code == 200 and me.json()["user"]["email"] == email:
            ok("session cookie works")
        else:
            fail(f"me {me.status_code}")

        mismatch = client.post("/api/auth/register", json={
            "name": "X", "email": "other@example.com", "password": "abcdefgh", "confirm_password": "ijklmnop",
        })
        if mismatch.status_code == 422:
            ok("password mismatch 422")
        else:
            fail(f"mismatch {mismatch.status_code}")

        sample = "App,Category,Rating,Reviews,Installs,Price,Size\nFoo,Tools,4.2,10,1000,0,12M\nBar,Education,1.9,5,1000000+,0,8M\n"
        up2 = client.post("/api/datasets/upload", files={"file": ("tiny.csv", sample.encode(), "text/csv")})
        if up2.status_code == 200 and up2.json()["validation"]["ok"]:
            ok("csv upload + validation")
            ds_id = up2.json()["dataset"]["id"]
            proc = client.post(f"/api/datasets/{ds_id}/process")
            if proc.status_code == 200 and proc.json()["dataset"]["status"] == "ready":
                ok("dataset cleaned separately")
            else:
                fail(f"process {proc.status_code} {proc.text[:200]}")
        else:
            fail(f"upload auth {up2.status_code} {up2.text[:200]}")

        al = client.post("/api/alerts", json={
            "name": "Low rating", "enabled": True,
            "rule": {"kind": "rating_below", "threshold": 3.0},
        })
        if al.status_code == 200:
            ok("create alert")
            ev = client.post("/api/alerts/evaluate")
            if ev.status_code == 200 and "not live" in ev.json()["disclaimer"].lower():
                ok("evaluate snapshot disclaimer")
            else:
                fail(f"evaluate {ev.status_code}")
        else:
            fail(f"alert {al.status_code} {al.text[:200]}")

        layout = client.put("/api/me/dashboard", json={"widgets": ["kpis"], "hidden": ["extras"], "hidden_kpis": []})
        if layout.status_code == 200:
            ok("save dashboard layout")
        else:
            fail(f"layout {layout.status_code}")

        pred = client.post("/api/predict/rating", json={
            "category": "Education", "size_mb": 24, "price": 0, "reviews": 1200,
        })
        if pred.status_code == 200 and pred.json().get("predicted_rating"):
            ok("existing rating endpoint still live")
        else:
            fail(f"predict {pred.status_code}")

        insights = client.get("/api/insights")
        if insights.status_code == 200:
            ok("insights endpoint intact")
        else:
            fail(f"insights {insights.status_code}")

        client.post("/api/auth/logout")
        gone = client.get("/api/auth/me")
        if gone.status_code == 401:
            ok("logout clears session")
        else:
            fail(f"logout me {gone.status_code}")

    if failures:
        print("PHASE4 FAIL", len(failures))
        raise SystemExit(1)
    print("PHASE4 API OK")


if __name__ == "__main__":
    test_phase4()
