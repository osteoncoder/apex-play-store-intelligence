#!/usr/bin/env python3
"""Phase 4 workspace API: auth, reports, datasets, alerts, prefs."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from catalog import Catalog, catalog
from ml_phase3 import AnomalyIndex, anomaly_index
from reports_builder import KPI_KEYS, CHART_KEYS, build_report, to_csv_bytes, to_pdf_bytes, to_xlsx_bytes
import workspace_db as db

router = APIRouter()
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_UPLOAD = 12 * 1024 * 1024
_user_cats: dict[int, Catalog] = {}
_user_anom: dict[int, AnomalyIndex] = {}


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("email is not valid")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        v = " ".join(v.split())
        if not v:
            raise ValueError("name required")
        return v


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=128)


class ProfileIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    theme: str | None = Field(default=None, max_length=12)
    export_pref: str | None = Field(default=None, max_length=12)
    notif_pref: str | None = Field(default=None, max_length=12)


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class LayoutIn(BaseModel):
    widgets: list[str] | None = None
    hidden: list[str] | None = None
    hidden_kpis: list[str] | None = None


class ReportSpec(BaseModel):
    report_type: str = Field(default="overall")
    title: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=800)
    generated_on: str | None = Field(default=None, max_length=32)
    categories: list[str] = Field(default_factory=list)
    kpis: list[str] = Field(default_factory=list)
    charts: list[str] = Field(default_factory=list)
    app_id: str | None = None
    app_ids: list[str] = Field(default_factory=list)

    @field_validator("report_type")
    @classmethod
    def _rt(cls, v):
        allowed = {"overall", "category", "app", "comparison", "ml_performance", "anomalies"}
        if v not in allowed:
            raise ValueError("unsupported report_type")
        return v


class AlertIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    enabled: bool = True
    rule: dict


class HistoryIn(BaseModel):
    pred_type: str = Field(min_length=2, max_length=32)
    model_id: str | None = None
    inputs: dict
    output: dict


def _cookie(request: Request) -> str | None:
    return request.cookies.get(db.COOKIE)


def current_user(request: Request, required: bool = True) -> dict | None:
    u = db.session_user(_cookie(request))
    if required and u is None:
        raise HTTPException(status_code=401, detail="Sign in required")
    return u


def _set_session(response: Response, token: str) -> None:
    from prod_config import COOKIE_SECURE
    response.set_cookie(
        db.COOKIE, token, httponly=True, samesite="lax", secure=COOKIE_SECURE,
        max_age=db.SESSION_DAYS * 86400, path="/",
    )


def active_catalog(request: Request) -> Catalog:
    user = current_user(request, required=False)
    if user and user.get("selected_dataset_id"):
        ds_id = int(user["selected_dataset_id"])
        if ds_id in _user_cats:
            return _user_cats[ds_id]
        rec = db.get_dataset(ds_id, user["id"])
        if rec and rec.get("status") == "ready" and rec.get("path_cleaned") and Path(rec["path_cleaned"]).exists():
            df = pd.read_csv(rec["path_cleaned"])
            report = json.loads(rec["report_json"] or "{}")
            c = Catalog.from_frame(
                df, source=f"upload:{rec['filename']}", is_sample=True,
                report=report, dataset_key=f"user:{ds_id}",
            )
            _user_cats[ds_id] = c
            return c
    if not catalog.loaded():
        raise HTTPException(status_code=503, detail="App catalog not loaded — run: python clean.py")
    return catalog


def active_anomalies(cat: Catalog) -> AnomalyIndex:
    key = getattr(cat, "dataset_key", "apex")
    if key == "apex":
        return anomaly_index
    if key.startswith("user:"):
        ds_id = int(key.split(":")[1])
        if ds_id not in _user_anom:
            idx = AnomalyIndex()
            idx.build(cat.df)
            _user_anom[ds_id] = idx
        return _user_anom[ds_id]
    return anomaly_index


def dataset_meta(request: Request, cat: Catalog) -> dict:
    user = current_user(request, required=False)
    label = "APEX default"
    ds_id = None
    if user and user.get("selected_dataset_id"):
        rec = db.get_dataset(int(user["selected_dataset_id"]), user["id"])
        if rec and getattr(cat, "dataset_key", "") == f"user:{rec['id']}":
            label = rec["filename"]
            ds_id = rec["id"]
    return {
        "id": ds_id,
        "key": getattr(cat, "dataset_key", "apex"),
        "label": label,
        "source": cat.source,
        "is_sample": cat.is_sample,
        "n": int(len(cat.df)) if cat.loaded() else 0,
        "is_default": getattr(cat, "dataset_key", "apex") == "apex",
    }


@router.get("/api/workspace")
def api_workspace(request: Request):
    user = current_user(request, required=False)
    cat = active_catalog(request)
    out = {
        "user": db.public_user(user) if user else None,
        "dataset": dataset_meta(request, cat),
        "unread": db.unread_count(user["id"]) if user else 0,
        "layout": db.get_layout(user["id"]) if user else None,
        "report_options": {
            "types": ["overall", "category", "app", "comparison", "ml_performance", "anomalies"],
            "kpis": KPI_KEYS,
            "charts": CHART_KEYS,
        },
    }
    return out


@router.post("/api/auth/register")
def api_register(body: RegisterIn, response: Response):
    if body.password != body.confirm_password:
        raise HTTPException(status_code=422, detail="Passwords do not match")
    if db.get_user_by_email(body.email):
        raise HTTPException(status_code=409, detail="An account with that email already exists")
    user = db.create_user(body.name, body.email, body.password)
    token = db.create_session(user["id"])
    _set_session(response, token)
    return {"ok": True, "user": db.public_user(user)}


@router.post("/api/auth/login")
def api_login(body: LoginIn, response: Response):
    user = db.get_user_by_email(body.email)
    if not user or not db.verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    token = db.create_session(user["id"])
    _set_session(response, token)
    return {"ok": True, "user": db.public_user(user)}


@router.post("/api/auth/logout")
def api_logout(request: Request, response: Response):
    db.delete_session(_cookie(request))
    response.delete_cookie(db.COOKIE, path="/")
    return {"ok": True}


@router.get("/api/auth/me")
def api_me(request: Request):
    user = current_user(request)
    return {"user": db.public_user(user)}


@router.patch("/api/auth/profile")
def api_profile(body: ProfileIn, request: Request):
    user = current_user(request)
    fields = {}
    if body.name:
        fields["name"] = " ".join(body.name.split())
    if body.theme in ("dark", "light"):
        fields["theme"] = body.theme
    if body.export_pref in ("pdf", "xlsx", "csv"):
        fields["export_pref"] = body.export_pref
    if body.notif_pref in ("on", "off"):
        fields["notif_pref"] = body.notif_pref
    updated = db.update_user(user["id"], **fields)
    return {"user": db.public_user(updated)}


@router.post("/api/auth/password")
def api_password(body: PasswordIn, request: Request):
    user = current_user(request)
    if not db.verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    db.update_user(user["id"], password_hash=db.hash_password(body.new_password))
    return {"ok": True}


@router.get("/api/me/watchlist")
def api_watch_get(request: Request):
    user = current_user(request)
    return {"ids": db.watchlist_ids(user["id"])}


@router.post("/api/me/watchlist/{app_id}")
def api_watch_add(app_id: str, request: Request):
    user = current_user(request)
    if len(app_id) > 80:
        raise HTTPException(status_code=422, detail="invalid app_id")
    return {"ids": db.watchlist_set(user["id"], app_id, True)}


@router.delete("/api/me/watchlist/{app_id}")
def api_watch_del(app_id: str, request: Request):
    user = current_user(request)
    return {"ids": db.watchlist_set(user["id"], app_id, False)}


@router.get("/api/me/history")
def api_hist_get(request: Request):
    user = current_user(request)
    return {"rows": db.list_predictions(user["id"])}


@router.post("/api/me/history")
def api_hist_add(body: HistoryIn, request: Request):
    user = current_user(request)
    row = db.add_prediction(user["id"], body.pred_type, body.model_id, body.inputs, body.output)
    return {"row": row}


@router.delete("/api/me/history/{pid}")
def api_hist_del(pid: int, request: Request):
    user = current_user(request)
    if not db.delete_prediction(pid, user["id"]):
        raise HTTPException(status_code=404, detail="History entry not found")
    return {"ok": True}


@router.get("/api/me/dashboard")
def api_dash_get(request: Request):
    user = current_user(request)
    return {"layout": db.get_layout(user["id"])}


@router.put("/api/me/dashboard")
def api_dash_put(body: LayoutIn, request: Request):
    user = current_user(request)
    layout = body.model_dump()
    return {"layout": db.set_layout(user["id"], layout)}


@router.post("/api/reports/preview")
def api_report_preview(body: ReportSpec, request: Request):
    cat = active_catalog(request)
    metrics = anomalies = None
    if body.report_type == "ml_performance":
        p = Path(__file__).resolve().parent / "ml" / "artifacts" / "metrics.json"
        if not p.exists():
            raise HTTPException(status_code=503, detail="Metrics not found — run: python train_models.py")
        metrics = json.loads(p.read_text())
    if body.report_type == "anomalies":
        idx = active_anomalies(cat)
        if not idx.fitted:
            raise HTTPException(status_code=503, detail="Anomaly index not built")
        anomalies = idx.query(None, 1, 25)
    try:
        payload = build_report(cat, body.model_dump(), metrics=metrics, anomalies=anomalies)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    user = current_user(request, required=False)
    saved = None
    if user:
        saved = db.save_report_spec(user["id"], payload["title"], payload["report_type"], body.model_dump())
    return {"report": payload, "saved": saved}


@router.post("/api/reports/download")
def api_report_download(body: ReportSpec, request: Request, fmt: str = Query(default="pdf")):
    if fmt not in ("pdf", "xlsx", "csv"):
        raise HTTPException(status_code=422, detail="fmt must be pdf, xlsx, or csv")
    cat = active_catalog(request)
    metrics = anomalies = None
    if body.report_type == "ml_performance":
        p = Path(__file__).resolve().parent / "ml" / "artifacts" / "metrics.json"
        if not p.exists():
            raise HTTPException(status_code=503, detail="Metrics not found")
        metrics = json.loads(p.read_text())
    if body.report_type == "anomalies":
        anomalies = active_anomalies(cat).query(None, 1, 40)
    try:
        payload = build_report(cat, body.model_dump(), metrics=metrics, anomalies=anomalies)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if fmt == "pdf":
        data, media, name = to_pdf_bytes(payload), "application/pdf", "apex-report.pdf"
    elif fmt == "xlsx":
        data, media, name = to_xlsx_bytes(payload), \
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "apex-report.xlsx"
    else:
        data, media, name = to_csv_bytes(payload), "text/csv", "apex-report.csv"
    return StreamingResponse(iter([data]), media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/api/reports/saved")
def api_reports_saved(request: Request):
    user = current_user(request)
    return {"reports": db.list_saved_reports(user["id"])}


def _validate_upload(df: pd.DataFrame) -> dict:
    from clean import find_col, parse_price, parse_rating

    errors, warnings = [], []
    app_col = find_col(df, "App", "Name", "App Name", "app")
    cat_col = find_col(df, "Category", "Genre", "category")
    if app_col is None:
        errors.append("Missing application name column (App / App Name).")
    if cat_col is None:
        errors.append("Missing category column.")
    rating_col = find_col(df, "Rating", "rating")
    price_col = find_col(df, "Price", "price")
    invalid_rating = invalid_price = 0
    if rating_col:
        for v in df[rating_col].head(5000):
            parsed = parse_rating(v)
            if pd.notna(v) and str(v).strip() not in ("", "nan") and pd.isna(parsed):
                invalid_rating += 1
        if invalid_rating:
            warnings.append(f"{invalid_rating} sample cells are not valid 1–5 ratings (will be missing after clean).")
    else:
        warnings.append("No Rating column — rating KPIs will be incomplete.")
    if price_col:
        for v in df[price_col].head(5000):
            if str(v).strip() in ("", "nan", "None"):
                continue
            try:
                parse_price(v)
            except Exception:
                invalid_price += 1
        if invalid_price:
            warnings.append(f"{invalid_price} price cells may not parse.")
    preview = df.head(15).fillna("").astype(str).to_dict("records")
    missing = int(df.isna().sum().sum())
    dups = int(df.duplicated().sum())
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "columns": [str(c) for c in df.columns],
        "n_raw": int(len(df)),
        "n_preview": len(preview),
        "preview": preview,
        "missing_cells": missing,
        "duplicate_rows": dups,
        "invalid_rating_sample": invalid_rating,
        "mapped": {"app": app_col, "category": cat_col, "rating": rating_col, "price": price_col},
    }


@router.post("/api/datasets/upload")
async def api_ds_upload(request: Request, file: UploadFile = File(...)):
    user = current_user(request)
    name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(file.filename or "upload.csv").name)[:80]
    if not name.lower().endswith(".csv"):
        raise HTTPException(status_code=422, detail="Only CSV uploads are accepted")
    if ".." in name or "/" in name or "\\" in name:
        raise HTTPException(status_code=422, detail="Invalid file name")
    raw = await file.read()
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(status_code=413, detail="File exceeds 12 MB")
    if len(raw) < 8:
        raise HTTPException(status_code=422, detail="File is empty")
    dest_dir = db.UPLOAD_ROOT / str(user["id"])
    dest_dir.mkdir(parents=True, exist_ok=True)
    # id assigned after insert; write temp then move
    tmp = dest_dir / f"incoming_{name}"
    tmp.write_bytes(raw)
    try:
        df = pd.read_csv(tmp, dtype=str, nrows=20001)
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"CSV could not be parsed: {exc}") from exc
    if len(df) > 20000:
        warnings_extra = "File has more than 20,000 rows; only the first 20,000 will be processed."
        df = df.head(20000)
    else:
        warnings_extra = None
    validation = _validate_upload(df)
    if warnings_extra:
        validation["warnings"] = [warnings_extra] + validation["warnings"]
    rec = db.insert_dataset(user["id"], name, str(tmp), int(len(df)), validation)
    final = dest_dir / f"{rec['id']}_raw.csv"
    tmp.replace(final)
    rec = db.update_dataset(rec["id"], user["id"])  # no-op keep
    db.connect().execute("UPDATE datasets SET path_raw=? WHERE id=?", (str(final), rec["id"]))
    db.connect().commit()
    rec = db.get_dataset(rec["id"], user["id"])
    return {"dataset": _ds_public(rec), "validation": validation}


@router.post("/api/datasets/{ds_id}/process")
def api_ds_process(ds_id: int, request: Request):
    user = current_user(request)
    rec = db.get_dataset(ds_id, user["id"])
    if not rec:
        raise HTTPException(status_code=404, detail="Dataset not found")
    from clean import clean, load_raw
    raw_path = Path(rec["path_raw"])
    if not raw_path.exists():
        raise HTTPException(status_code=404, detail="Uploaded file missing on disk")
    df_raw = load_raw(raw_path)
    cleaned, report = clean(df_raw)
    if cleaned.empty:
        db.update_dataset(ds_id, user["id"], status="failed", report_json=json.dumps(report))
        raise HTTPException(status_code=422, detail="Cleaning produced no rows — check required App and Category columns")
    dest = db.UPLOAD_ROOT / str(user["id"]) / f"{ds_id}_cleaned.csv"
    cleaned.to_csv(dest, index=False)
    rec = db.update_dataset(
        ds_id, user["id"], status="ready", n_cleaned=int(len(cleaned)),
        path_cleaned=str(dest), report_json=json.dumps(report),
    )
    _user_cats.pop(ds_id, None)
    _user_anom.pop(ds_id, None)
    return {"dataset": _ds_public(rec), "report": report}


@router.post("/api/datasets/{ds_id}/activate")
def api_ds_activate(ds_id: int, request: Request):
    user = current_user(request)
    if ds_id == 0:
        db.update_user(user["id"], selected_dataset_id=None)
        return {"ok": True, "dataset": dataset_meta(request, catalog)}
    rec = db.get_dataset(ds_id, user["id"])
    if not rec:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if rec["status"] != "ready":
        raise HTTPException(status_code=422, detail="Process the dataset before selecting it for analysis")
    db.update_user(user["id"], selected_dataset_id=ds_id)
    cat = active_catalog(request)
    evaluate_alerts_for(user, cat)
    return {"ok": True, "dataset": dataset_meta(request, cat)}


@router.get("/api/datasets")
def api_ds_list(request: Request):
    user = current_user(request)
    return {"datasets": [_ds_public(r) for r in db.list_datasets(user["id"])],
            "selected_dataset_id": user.get("selected_dataset_id")}


@router.get("/api/datasets/{ds_id}/cleaned")
def api_ds_download_cleaned(ds_id: int, request: Request):
    user = current_user(request)
    rec = db.get_dataset(ds_id, user["id"])
    if not rec or not rec.get("path_cleaned"):
        raise HTTPException(status_code=404, detail="Cleaned file not available")
    path = Path(rec["path_cleaned"])
    data = path.read_bytes()
    return StreamingResponse(iter([data]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="cleaned-{rec["filename"]}"'})


@router.delete("/api/datasets/{ds_id}")
def api_ds_delete(ds_id: int, request: Request):
    user = current_user(request)
    rec = db.delete_dataset(ds_id, user["id"])
    if not rec:
        raise HTTPException(status_code=404, detail="Dataset not found")
    _user_cats.pop(ds_id, None)
    _user_anom.pop(ds_id, None)
    for key in ("path_raw", "path_cleaned"):
        p = rec.get(key)
        if p:
            Path(p).unlink(missing_ok=True)
    return {"ok": True}


def _ds_public(r: dict) -> dict:
    val = json.loads(r["validation_json"] or "{}") if r.get("validation_json") else {}
    return {
        "id": r["id"],
        "filename": r["filename"],
        "uploaded_at": r["uploaded_at"],
        "n_raw": r["n_raw"],
        "n_cleaned": r["n_cleaned"],
        "status": r["status"],
        "validation": val,
        "has_cleaned": bool(r.get("path_cleaned")),
    }


@router.get("/api/alerts")
def api_alerts_list(request: Request):
    user = current_user(request)
    return {"alerts": db.list_alerts(user["id"])}


@router.post("/api/alerts")
def api_alerts_create(body: AlertIn, request: Request):
    user = current_user(request)
    _validate_rule(body.rule)
    row = db.save_alert(user["id"], body.name, body.rule, body.enabled)
    return {"alert": row}


@router.patch("/api/alerts/{aid}")
def api_alerts_patch(aid: int, body: AlertIn, request: Request):
    user = current_user(request)
    if not db.get_alert(aid, user["id"]):
        raise HTTPException(status_code=404, detail="Alert not found")
    _validate_rule(body.rule)
    return {"alert": db.save_alert(user["id"], body.name, body.rule, body.enabled, alert_id=aid)}


@router.delete("/api/alerts/{aid}")
def api_alerts_del(aid: int, request: Request):
    user = current_user(request)
    if not db.delete_alert(aid, user["id"]):
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"ok": True}


@router.post("/api/alerts/evaluate")
def api_alerts_eval(request: Request):
    user = current_user(request)
    cat = active_catalog(request)
    n = evaluate_alerts_for(user, cat)
    return {
        "evaluated": n,
        "unread": db.unread_count(user["id"]),
        "disclaimer": "Rules ran against the current static snapshot. This is not live Play Store monitoring.",
    }


@router.get("/api/notifications")
def api_notifs(request: Request):
    user = current_user(request)
    return {"notifications": db.list_notifications(user["id"]), "unread": db.unread_count(user["id"])}


@router.post("/api/notifications/{nid}/read")
def api_notif_read(nid: int, request: Request):
    user = current_user(request)
    db.mark_read(nid, user["id"])
    return {"ok": True, "unread": db.unread_count(user["id"])}


def _validate_rule(rule: dict) -> None:
    kind = (rule or {}).get("kind")
    allowed = {"rating_below", "high_installs_low_rating", "category_stat", "new_anomaly"}
    if kind not in allowed:
        raise HTTPException(status_code=422, detail="Unknown alert kind")


def evaluate_alerts_for(user: dict, cat: Catalog) -> int:
    if (user.get("notif_pref") or "on") == "off":
        return 0
    n = 0
    df = cat.df
    idx = active_anomalies(cat)
    for alert in db.list_alerts(user["id"]):
        if not alert["enabled"]:
            continue
        hits = _match_rule(alert["rule"], df, idx)
        for title, body, fp in hits[:20]:
            if db.add_notification(user["id"], title, body, alert["id"], fp):
                n += 1
    return n


def _match_rule(rule: dict, df: pd.DataFrame, idx: AnomalyIndex) -> list[tuple[str, str, str]]:
    kind = rule.get("kind")
    out = []
    if kind == "rating_below":
        thr = float(rule.get("threshold") or 3.5)
        app_id = rule.get("app_id")
        sub = df[df["rating"].notna() & (df["rating"] < thr)]
        if app_id:
            sub = sub[sub["app_id"] == app_id]
        for _, r in sub.head(15).iterrows():
            title = f"{r['app']} rating below {thr}"
            body = f"{r['app']} is rated {float(r['rating']):.2f} in this snapshot (threshold {thr})."
            out.append((title, body, f"rb:{r['app_id']}:{thr}"))
    elif kind == "high_installs_low_rating":
        imin = float(rule.get("installs_min") or 1_000_000)
        rmax = float(rule.get("rating_max") or 3.5)
        sub = df[df["installs"].notna() & df["rating"].notna() & (df["installs"] >= imin) & (df["rating"] <= rmax)]
        for _, r in sub.head(15).iterrows():
            title = "High installs with a low rating"
            body = f"{r['app']}: {int(r['installs']):,} reported install floor, rating {float(r['rating']):.2f}."
            out.append((title, body, f"hilr:{r['app_id']}"))
    elif kind == "category_stat":
        catn = str(rule.get("category") or "")
        metric = rule.get("metric") or "n_apps"
        op = rule.get("op") or "gt"
        value = float(rule.get("value") or 0)
        slice_ = df[df["category"].astype(str).str.casefold() == catn.casefold()]
        stats = {
            "n_apps": float(len(slice_)),
            "avg_rating": float(slice_["rating"].mean()) if slice_["rating"].notna().any() else 0.0,
            "sum_installs": float(slice_["installs"].fillna(0).sum()),
        }
        got = stats.get(metric, 0.0)
        ok = got > value if op == "gt" else got < value
        if ok:
            title = f"{catn} crossed {metric} threshold"
            body = f"{metric}={got:.2f} ({op} {value}) on the current snapshot. Not a live feed."
            out.append((title, body, f"cat:{catn}:{metric}:{op}:{value}:{int(got)}"))
    elif kind == "new_anomaly":
        code = rule.get("type")
        rows = idx.rows if idx.fitted else []
        if code:
            rows = [r for r in rows if any(x["code"] == code for x in r["reasons"])]
        for r in rows[:15]:
            title = "Anomaly flagged in snapshot"
            body = f"{r['app']} — {', '.join(x['label'] for x in r['reasons'])}. Not a fraud verdict."
            out.append((title, body, f"anom:{r['app_id']}"))
    return out
