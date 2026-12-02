#!/usr/bin/env python3
"""
app.py — FastAPI backend for the APEX dashboard (ML sections 07-09).

Serves:
    /                      the static dashboard (index.html + assets)
    /api/health            model availability (no fake states)
    /api/metrics           combined evaluation metrics (section 09)
    /api/predict/rating    M1 inference — saved pipeline, NO retraining
    /api/predict/tier      M2 inference — primary model = without Reviews
    /api/apps              paginated, filterable catalog
    /api/apps/search       typeahead by app name
    /api/apps/compare      2–5 app comparison + per-metric insights
    /api/apps/{app_id}     one app + category benchmark + similar apps
    /api/categories        category ranking table
    /api/categories/detail one category vs overall + leaders
    /api/market            market intelligence snapshot (filterable)
    /api/insights          last rule-based insight run
    POST /api/insights/generate

If the model artifacts are missing (training never run), endpoints return
503 and the UI shows a clear "unavailable" state — never random/demo values.

Run:
    python app.py                 # http://0.0.0.0:8000
    # or: uvicorn app:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import json
import math
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from prod_config import ALLOWED_HOSTS, CORS_ORIGINS, IS_PROD, APEX_ENV  # noqa: E402

ROOT = Path(__file__).resolve().parent
ART = ROOT / "ml" / "artifacts"

sys.path.insert(0, str(ROOT))
# Single source of truth: a hand-typed category is normalized exactly like the
# training categories were (trim, underscores/hyphens -> spaces, title case,
# documented typo fix) instead of being fed raw to the one-hot encoder.
from clean import clean_category  # noqa: E402
from catalog import catalog  # noqa: E402
from ml_phase3 import (  # noqa: E402
    comparison_payload,
    deployed_importances,
    interpret_rating,
    interpret_tier,
    local_ablation,
    permutation_raw_inputs,
)
import workspace_db as workspace_db  # noqa: E402
from workspace_api import (  # noqa: E402
    router as workspace_router,
    active_anomalies,
    active_catalog,
)

MODEL_SPECS = {
    "m1": ART / "m1_rating" / "pipeline.joblib",
    "m2": ART / "m2_tier_without_reviews" / "pipeline.joblib",  # primary
}

state: dict = {"m1": None, "m2": None, "m1_meta": None, "m2_meta": None}


def load_artifacts() -> None:
    for key, path in MODEL_SPECS.items():
        if path.exists():
            state[key] = joblib.load(path)
            meta_path = path.parent / "meta.json"
            if meta_path.exists():
                state[f"{key}_meta"] = json.loads(meta_path.read_text())


@asynccontextmanager
async def lifespan(_: FastAPI):
    workspace_db.connect()
    try:
        workspace_db.ensure_admin()  # idempotent: creates default admin (admin@apex.com / 9210@admin) once
    except Exception as exc:  # never block startup if seeding fails
        print("warn: ensure_admin failed:", exc)
    load_artifacts()
    try:
        catalog.load()
        from ml_phase3 import anomaly_index
        anomaly_index.build(catalog.df)
    except FileNotFoundError:
        # Explorer endpoints return 503; the existing dashboard still serves.
        pass
    yield


app = FastAPI(title="APEX Play Store Intelligence", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
if CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type"],
    )
if IS_PROD and ALLOWED_HOSTS and ALLOWED_HOSTS != ["*"]:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
app.include_router(workspace_router)


class RatingIn(BaseModel):
    category: str = Field(min_length=1, max_length=120)
    size_mb: float | None = Field(default=None, ge=0, le=1_000_000)
    price: float | None = Field(default=None, ge=0, le=100_000)
    reviews: int | None = Field(default=None, ge=0, le=10_000_000_000)

    @field_validator("reviews", mode="before")
    @classmethod
    def _round_review_count(cls, v):
        """Reviews is a count: a fractional value (e.g. 1200.5) is rounded, not
        rejected with a 422 — the model input is log1p(reviews)."""
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                raise ValueError("reviews must be a finite number")
            return int(round(v))
        return v


class TierIn(BaseModel):
    category: str = Field(min_length=1, max_length=120)
    size_mb: float | None = Field(default=None, ge=0, le=1_000_000)
    price: float | None = Field(default=None, ge=0, le=100_000)


def _assumptions(size_mb, price, reviews=None, has_reviews=False) -> list[str]:
    a = []
    if size_mb is None:
        a.append("size omitted → imputed to the training-set median")
    if price is None:
        a.append("price omitted → treated as free ($0)")
    # Only M1 has a reviews input; for M2 "no reviews field" is not an assumption.
    if has_reviews and reviews is None:
        a.append("reviews omitted → treated as 0")
    a.append("listed price is a price tag, not observed revenue")
    return a


def _build_frame(row: dict, meta: dict) -> pd.DataFrame:
    """Frame with EXACTLY the columns the saved preprocessor was fitted with."""
    return pd.DataFrame([row])[meta["features"]]


def _normalized_category(raw: str) -> str:
    """clean.py's category normalization — the same one applied to training data.

    Without this, a hand-typed category ("education") would not match the
    trained one ("Education") and the one-hot encoder would silently treat it
    as an unseen category, returning a different prediction for the same app.
    """
    cat = clean_category(raw)
    if cat is None or not cat.strip():
        raise HTTPException(status_code=422,
                            detail="category must contain at least one letter or digit")
    return cat.strip()


def _known_categories(pipe) -> set[str]:
    """Categories the fitted encoder actually saw during training."""
    try:
        enc = pipe.named_steps["prep"].named_transformers_["cat"].named_steps["onehot"]
        return {str(c) for c in enc.categories_[0]}
    except Exception:
        return set()


def _category_assumption(pipe, category: str) -> str | None:
    """Honest note when the (normalized) category was never seen in training."""
    known = _known_categories(pipe)
    if known and category not in known:
        return (f"category {category!r} was not seen in training → encoded as an unknown "
                f"category (the model knows {len(known)} categories)")
    return None


def _round(d: dict) -> dict:
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}


@app.get("/api/health")
def health():
    m1, m2 = state["m1"] is not None, state["m2"] is not None
    sample = bool(state["m2_meta"] and state["m2_meta"].get("dataset", {}).get("is_sample")) \
        or bool(state["m1_meta"] and state["m1_meta"].get("dataset", {}).get("is_sample"))
    return {
        "ok": True,
        "models_loaded": m1 and m2,
        "m1_rating": m1,
        "m2_tier_without_reviews": m2,
        "trained_on_sample_dataset": sample,
        "env": APEX_ENV,
        "catalog_loaded": catalog.loaded(),
        "catalog_rows": int(len(catalog.df)) if catalog.loaded() else 0,
    }


@app.get("/api/metrics")
def metrics():
    p = ART / "metrics.json"
    if not p.exists():
        raise HTTPException(status_code=503, detail="Metrics not found — run: python train_models.py")
    return json.loads(p.read_text())


@app.post("/api/predict/rating")
def predict_rating(body: RatingIn):
    if state["m1"] is None:
        raise HTTPException(status_code=503, detail="M1 model not loaded — run: python train_models.py")
    meta = state["m1_meta"] or {}
    if not meta.get("features"):
        raise HTTPException(status_code=503, detail="M1 model metadata missing — re-run: python train_models.py")
    category = _normalized_category(body.category)
    row = {
        "category": category,
        "size_mb": body.size_mb if body.size_mb is not None else np.nan,
        "price": body.price if body.price is not None else 0.0,
        "price_is_positive": 1.0 if (body.price or 0.0) > 0 else 0.0,
        "reviews_log": float(np.log1p(body.reviews or 0)),
    }
    X = _build_frame(row, meta)
    raw_pred = float(state["m1"].predict(X)[0])
    # Play ratings are defined on [1, 5]; clip extrapolated predictions to the
    # target's own domain and say so when clipping was needed.
    pred = float(np.clip(raw_pred, 1.0, 5.0))
    assumptions = _assumptions(body.size_mb, body.price, body.reviews, has_reviews=True)
    if pred != raw_pred:
        assumptions.append(f"raw prediction {raw_pred:.3f} clipped to the rating domain [1, 5]")
    hint = _category_assumption(state["m1"], category)
    if hint:
        assumptions.append(hint)
    features_used = {
        "category": category,
        "size_mb": body.size_mb,
        "price": 0.0 if body.price is None else body.price,
        "price_is_positive": 1.0 if (body.price or 0.0) > 0 else 0.0,
        "reviews_log": float(np.log1p(body.reviews or 0)),
        "reviews": body.reviews if body.reviews is not None else 0,
        "type": "Paid" if (body.price or 0.0) > 0 else "Free",
    }
    explanation = local_ablation(state["m1"], meta, row, "rating")
    return {
        "predicted_rating": round(pred, 3),
        "prediction_interval": None,
        "category_used": category,
        "category_changed": body.category.strip() != category,
        "model": meta.get("model"),
        "features_used": features_used,
        "local_explanation": explanation,
        "interpretation": interpret_rating(pred, assumptions, meta.get("test_metrics") or {}),
        "test_metrics": _round({k: v for k, v in (meta.get("test_metrics") or {}).items() if isinstance(v, float)}),
        "n_test": meta.get("n_test"),
        "assumptions": assumptions,
        "warning": "Model estimate on a cross-sectional snapshot — not a pre-launch or future rating guarantee.",
        "limitations": [
            "Installs are not an M1 input (excluded to avoid using the popularity target as a feature).",
            "No prediction interval is available for this Gradient Boosting pipeline.",
            "Weak R² means many apps with the same profile will not match this number.",
        ],
    }


@app.post("/api/predict/tier")
def predict_tier(body: TierIn):
    if state["m2"] is None:
        raise HTTPException(status_code=503,
                            detail="M2 model not loaded — run: python train_models.py")
    meta = state["m2_meta"] or {}
    if not meta.get("features"):
        raise HTTPException(status_code=503, detail="M2 model metadata missing — re-run: python train_models.py")
    category = _normalized_category(body.category)
    row = {
        "category": category,
        "size_mb": body.size_mb if body.size_mb is not None else np.nan,
        "price": body.price if body.price is not None else 0.0,
        "price_is_positive": 1.0 if (body.price or 0.0) > 0 else 0.0,
    }
    X = _build_frame(row, meta)
    pipe = state["m2"]
    proba = pipe.predict_proba(X)[0]
    labels = list(pipe.classes_)
    probs = {str(l): float(p) for l, p in zip(labels, proba)}
    pred_tier = str(labels[int(np.argmax(proba))])
    tm = meta.get("test_metrics", {})
    assumptions = _assumptions(body.size_mb, body.price)
    hint = _category_assumption(pipe, category)
    if hint:
        assumptions.append(hint)
    explanation = local_ablation(pipe, meta, row, "tier")
    return {
        "predicted_tier": pred_tier,
        "probabilities": {k: round(v, 4) for k, v in probs.items()},
        "tier_order": meta.get("labels", TIER_ORDER_FALLBACK),
        "classes": list(pipe.classes_) if hasattr(pipe, "classes_") else meta.get("labels", TIER_ORDER_FALLBACK),
        "category_used": category,
        "category_changed": body.category.strip() != category,
        "model": meta.get("model"),
        "features_used": {
            "category": category,
            "size_mb": body.size_mb,
            "price": 0.0 if body.price is None else body.price,
            "price_is_positive": 1.0 if (body.price or 0.0) > 0 else 0.0,
            "type": "Paid" if (body.price or 0.0) > 0 else "Free",
        },
        "local_explanation": explanation,
        "interpretation": interpret_tier(pred_tier, probs, tm),
        "test_metrics": _round({k: v for k, v in tm.items() if isinstance(v, float)}),
        "assumptions": assumptions,
        "warning": "Probabilities are model estimates, not guarantees. "
                   "This model deliberately excludes Reviews (target proxy).",
        "limitations": [
            "Reviews and exact installs are not inputs; the target is a 4-band install floor.",
            "Accuracy is below the majority-class dummy — trust macro-F1 and the probability bar, not a single label.",
        ],
    }


TIER_ORDER_FALLBACK = ["Under 10K", "10K-1M", "1M-100M", "100M+"]


def _require_catalog() -> None:
    if not catalog.loaded():
        raise HTTPException(status_code=503, detail="App catalog not loaded — run: python clean.py")


def _active(request: Request):
    return active_catalog(request)


def _split_ids(raw: str) -> list[str]:
    ids = []
    seen = set()
    for part in (raw or "").split(","):
        aid = part.strip()
        if not aid or aid in seen:
            continue
        seen.add(aid)
        ids.append(aid)
    return ids


@app.get("/api/categories")
def api_categories(request: Request):
    cat = _active(request)
    rows = cat.category_table()
    return {
        "source": cat.source,
        "is_sample": cat.is_sample,
        "count": len(rows),
        "categories": rows,
        "notes": [
            "Install sums are totals of reported band lower bounds, not unique users.",
            "Average ratings exclude unrated apps.",
        ],
    }


@app.get("/api/categories/detail")
def api_category_detail(request: Request, name: str = Query(..., min_length=1, max_length=120)):
    cat = _active(request)
    hit = cat.category_detail(name)
    if hit is None:
        raise HTTPException(status_code=404, detail="Category not found in this catalog")
    return hit


@app.get("/api/market")
def api_market(
    request: Request,
    category: str | None = Query(default=None, max_length=120),
    app_type: str | None = Query(default=None, alias="type", max_length=16),
    rating_min: float | None = Query(default=None, ge=1, le=5),
):
    cat = _active(request)
    if app_type and app_type.strip().lower() not in ("free", "paid", "unknown", ""):
        raise HTTPException(status_code=422, detail="type must be Free, Paid, or Unknown")
    return cat.market(category=category, app_type=app_type, rating_min=rating_min)


@app.get("/api/insights")
def api_insights(request: Request):
    cat = _active(request)
    if cat.insights_cache is None:
        return {"generated": False, "message": "No insights yet — POST /api/insights/generate"}
    return {"generated": True, **cat.insights_cache}


@app.post("/api/insights/generate")
def api_insights_generate(request: Request):
    cat = _active(request)
    payload = cat.generate_insights()
    return {"generated": True, **payload}


_perm_cache: dict = {}


@app.get("/api/explain/global")
def api_explain_global(permutation: bool = Query(default=False)):
    if state["m1"] is None and state["m2"] is None:
        raise HTTPException(status_code=503, detail="Models not loaded — run: python train_models.py")
    out = {
        "shap": {"available": False, "reason": "SHAP is not a project dependency; local explanations use input ablation instead."},
        "m1_rating": {
            "deployed_importances": deployed_importances(state["m1"]) if state["m1"] is not None else None,
            "candidate_rf_importances": (state["m1_meta"] or {}).get("rf_feature_importances", [])[:12],
            "importances_from": (state["m1_meta"] or {}).get("importances_from"),
            "model": (state["m1_meta"] or {}).get("model"),
        },
        "m2_tier_without_reviews": {
            "deployed_importances": deployed_importances(state["m2"]) if state["m2"] is not None else None,
            "candidate_rf_importances": (state["m2_meta"] or {}).get("rf_feature_importances", [])[:12],
            "importances_from": (state["m2_meta"] or {}).get("importances_from"),
            "model": (state["m2_meta"] or {}).get("model"),
        },
        "notes": [
            "Global importances describe the model in aggregate. Local ablation on a prediction is a different view.",
            "Do not read importance as a causal driver of ratings or installs.",
        ],
    }
    if permutation:
        _require_catalog()
        if "m1" not in _perm_cache and state["m1"] is not None:
            _perm_cache["m1"] = permutation_raw_inputs(
                state["m1"], catalog.df, state["m1_meta"]["features"], "rating", "neg_mean_absolute_error"
            )
        if "m2" not in _perm_cache and state["m2"] is not None:
            _perm_cache["m2"] = permutation_raw_inputs(
                state["m2"], catalog.df, state["m2_meta"]["features"], "install_tier", "f1_macro"
            )
        out["m1_rating"]["permutation"] = _perm_cache.get("m1")
        out["m2_tier_without_reviews"]["permutation"] = _perm_cache.get("m2")
    return out


@app.post("/api/explain/rating")
def api_explain_rating(body: RatingIn):
    pred = predict_rating(body)
    return {"prediction": pred, "local_explanation": pred.get("local_explanation")}


@app.post("/api/explain/tier")
def api_explain_tier(body: TierIn):
    pred = predict_tier(body)
    return {"prediction": pred, "local_explanation": pred.get("local_explanation")}


@app.get("/api/models/compare")
def api_models_compare():
    p = ART / "metrics.json"
    if not p.exists():
        raise HTTPException(status_code=503, detail="Metrics not found — run: python train_models.py")
    return comparison_payload(json.loads(p.read_text()))


@app.get("/api/anomalies")
def api_anomalies(
    request: Request,
    anomaly_type: str | None = Query(default=None, alias="type", max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
    cat = _active(request)
    idx = active_anomalies(cat)
    if not idx.fitted:
        raise HTTPException(status_code=503, detail="Anomaly index not built")
    allowed = {None, "isolation_forest", "high_installs_low_rating", "high_reviews_low_rating",
               "extreme_size", "unusual_price", "rating_iqr"}
    if anomaly_type not in allowed:
        raise HTTPException(status_code=422, detail="Unknown anomaly type")
    return idx.query(anomaly_type, page, page_size)


@app.get("/api/apps/search")
def api_apps_search(
    request: Request,
    q: str = Query(default="", max_length=120),
    limit: int = Query(default=12, ge=1, le=30),
):
    cat = _active(request)
    return {"q": q, "apps": cat.search(q, limit)}


@app.get("/api/apps/compare")
def api_apps_compare(
    request: Request,
    ids: str = Query(..., min_length=1, max_length=400, description="Comma-separated app_id list"),
):
    cat = _active(request)
    app_ids = _split_ids(ids)
    if len(app_ids) < 2 or len(app_ids) > 5:
        raise HTTPException(status_code=422, detail="Compare requires between 2 and 5 distinct app ids")
    result = cat.compare(app_ids)
    if len(result["apps"]) < 2:
        raise HTTPException(status_code=404, detail="Fewer than 2 of the requested apps exist in the catalog")
    return result


@app.get("/api/apps/{app_id}")
def api_app_detail(request: Request, app_id: str):
    cat = _active(request)
    if len(app_id) > 80:
        raise HTTPException(status_code=422, detail="invalid app_id")
    hit = cat.get(app_id)
    if hit is None:
        raise HTTPException(status_code=404, detail="App not found")
    return hit


@app.get("/api/apps")
def api_apps(
    request: Request,
    q: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=120),
    rating_min: float | None = Query(default=None, ge=1, le=5),
    rating_max: float | None = Query(default=None, ge=1, le=5),
    installs_min: int | None = Query(default=None, ge=0),
    installs_max: int | None = Query(default=None, ge=0),
    app_type: str | None = Query(default=None, alias="type", max_length=16),
    sort: str = Query(default="installs", max_length=16),
    order: str = Query(default="desc", max_length=4),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
):
    cat = _active(request)
    if rating_min is not None and rating_max is not None and rating_min > rating_max:
        raise HTTPException(status_code=422, detail="rating_min cannot be greater than rating_max")
    if installs_min is not None and installs_max is not None and installs_min > installs_max:
        raise HTTPException(status_code=422, detail="installs_min cannot be greater than installs_max")
    if app_type and app_type.strip().lower() not in ("free", "paid", "unknown", ""):
        raise HTTPException(status_code=422, detail="type must be Free, Paid, or Unknown")
    if sort.lower() not in ("rating", "installs", "reviews", "size", "size_mb", "name", "app", "price"):
        raise HTTPException(status_code=422, detail="sort must be rating, installs, reviews, size, name, or price")
    if order.lower() not in ("asc", "desc"):
        raise HTTPException(status_code=422, detail="order must be asc or desc")
    result = cat.list_apps(
        q=q, category=category, rating_min=rating_min, rating_max=rating_max,
        installs_min=installs_min, installs_max=installs_max, app_type=app_type,
        sort=sort, order=order, page=page, page_size=page_size,
    )
    result["source"] = cat.source
    result["is_sample"] = cat.is_sample
    return result


class _SafeStatic(StaticFiles):
    """Static file serving that never exposes secrets, uploads, or dot-paths."""

    async def get_response(self, path: str, scope) -> "object":
        parts = Path(path).parts
        if any(p.startswith(".") for p in parts if p not in (".",)):
            raise HTTPException(status_code=404)
        low = Path(path).as_posix().lower()
        blocked = (
            low.startswith("data/uploads")
            or low.endswith(".db")
            or low.endswith(".env")
            or "workspace.db" in low
            or low.startswith("prod_config")
        )
        if blocked:
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)


app.mount("/", _SafeStatic(directory=ROOT, html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    from prod_config import PORT
    uvicorn.run("app:app", host="0.0.0.0", port=PORT, reload=False, proxy_headers=IS_PROD)
