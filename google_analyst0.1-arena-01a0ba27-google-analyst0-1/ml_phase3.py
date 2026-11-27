#!/usr/bin/env python3
"""
ml_phase3.py — explainability, anomaly flags, and model-comparison payloads.

Uses the already-fitted M1/M2 pipelines. Does not retrain them.
Local explanations are input-ablation deltas vs a reference profile — not SHAP
and not causal effects. Isolation Forest is an extra unsupervised detector
fit once on the catalog (not a replacement for M1/M2).
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd

NOTES_EXPLAIN = [
    "Feature importance is association inside the fitted model, not causation.",
    "Local contributions are ablation deltas vs a reference profile (median size / free / 0 reviews / unseen category), not SHAP values.",
    "Gradient Boosting does not expose prediction intervals here — none are invented.",
]
NOTES_ANOMALY = [
    "A flagged row is statistically unusual in this catalog snapshot — not proof of fraud, malware, or a bad listing.",
    "Installs are reported band lower bounds.",
    "Isolation Forest scores more-negative raw scores as more anomalous; displayed score is -score_samples (higher = more unusual).",
]


def _round(v, n=4):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return None
    return round(float(v), n)


def deployed_importances(pipe, top: int = 20) -> dict:
    """Impurity importances from the deployed pipeline's final estimator."""
    try:
        prep = pipe.named_steps["prep"]
        model = pipe.named_steps["model"]
        names = [str(x) for x in prep.get_feature_names_out()]
        if not hasattr(model, "feature_importances_"):
            return {"available": False, "reason": "deployed estimator has no feature_importances_"}
        imps = list(zip(names, [float(x) for x in model.feature_importances_]))
        imps.sort(key=lambda p: -p[1])
        grouped: dict[str, float] = {}
        for name, val in imps:
            key = name.split("__", 1)[-1]
            if key.startswith("category_"):
                g = "category (one-hot, summed)"
            else:
                g = key
            grouped[g] = grouped.get(g, 0.0) + val
        grouped_list = sorted(grouped.items(), key=lambda p: -p[1])
        return {
            "available": True,
            "source": "impurity importance of the deployed model (not the RF candidate table)",
            "top_encoded": [{"feature": a, "importance": _round(b)} for a, b in imps[:top]],
            "grouped": [{"feature": a, "importance": _round(b)} for a, b in grouped_list],
        }
    except Exception as exc:
        return {"available": False, "reason": str(exc)}


def _predict_value(pipe, meta: dict, row: dict, kind: str):
    X = pd.DataFrame([row])[meta["features"]]
    if kind == "rating":
        raw = float(pipe.predict(X)[0])
        return float(np.clip(raw, 1.0, 5.0)), raw
    proba = pipe.predict_proba(X)[0]
    labels = [str(x) for x in pipe.classes_]
    return {lab: float(p) for lab, p in zip(labels, proba)}, None


def local_ablation(pipe, meta: dict, row: dict, kind: str) -> dict:
    """Prediction-level explanation by ablating one input at a time."""
    features = list(meta.get("features") or [])
    full, raw = _predict_value(pipe, meta, row, kind)
    ref = {
        "category": "__UNSEEN_ABLATION__",
        "size_mb": np.nan,
        "price": 0.0,
        "price_is_positive": 0.0,
        "reviews_log": 0.0,
    }
    groups = []
    if "category" in features:
        groups.append(("category", ["category"]))
    if "size_mb" in features:
        groups.append(("size_mb", ["size_mb"]))
    if "price" in features or "price_is_positive" in features:
        cols = [c for c in ("price", "price_is_positive") if c in features]
        groups.append(("price / paid flag", cols))
    if "reviews_log" in features:
        groups.append(("reviews (log1p)", ["reviews_log"]))

    contribs = []
    pred_cls = None
    if kind == "tier":
        pred_cls = max(full, key=full.get)

    for label, cols in groups:
        ablated = dict(row)
        for c in cols:
            ablated[c] = ref[c]
        val, _ = _predict_value(pipe, meta, ablated, kind)
        if kind == "rating":
            delta = float(full) - float(val)
            contribs.append({
                "feature": label,
                "delta_rating": _round(delta, 4),
                "direction": "raises predicted rating" if delta > 0.01 else (
                    "lowers predicted rating" if delta < -0.01 else "near-neutral vs reference"
                ),
            })
        else:
            delta = float(full[pred_cls]) - float(val.get(pred_cls, 0.0))
            contribs.append({
                "feature": label,
                "delta_prob_predicted_class": _round(delta, 4),
                "direction": "raises P(predicted tier)" if delta > 0.01 else (
                    "lowers P(predicted tier)" if delta < -0.01 else "near-neutral vs reference"
                ),
            })

    contribs.sort(key=lambda c: -abs(
        c.get("delta_rating") or c.get("delta_prob_predicted_class") or 0
    ))
    return {
        "method": "input ablation vs reference profile",
        "not_shap": True,
        "not_causal": True,
        "reference": "size → training median (NaN); price $0 / free; reviews 0; category encoded as unseen",
        "prediction": full if kind == "tier" else _round(full, 3),
        "predicted_class": pred_cls,
        "contributions": contribs,
        "notes": NOTES_EXPLAIN,
    }


def interpret_rating(pred: float, assumptions: list[str], metrics: dict) -> str:
    tm = metrics or {}
    mae = tm.get("mae")
    r2 = tm.get("r2")
    band = "mid-high" if pred >= 4.0 else ("mid" if pred >= 3.5 else "below typical Play ratings")
    mae_txt = f" Held-out MAE is {mae:.3f} stars" if isinstance(mae, (int, float)) else ""
    r2_txt = f"; R² is {r2:.3f}, so profile features explain little rating variance" if isinstance(r2, (int, float)) else ""
    return (
        f"Predicted average rating {pred:.2f} / 5 ({band} for this snapshot)."
        f"{mae_txt}{r2_txt}. "
        "This is not a pre-launch or future rating. "
        + (" ".join(assumptions[:2]) if assumptions else "")
    )


def interpret_tier(pred: str, probs: dict, metrics: dict) -> str:
    p = probs.get(pred, 0)
    mac = (metrics or {}).get("macro_f1")
    extra = f" Primary model macro-F1 on the held-out test set is {mac:.3f}." if isinstance(mac, (int, float)) else ""
    return (
        f"Highest-probability install band is {pred} ({p:.1%} of the model's probability mass). "
        "Bands describe reported install-floor groups, not exact downloads. "
        "Reviews are excluded from this model on purpose (popularity proxy)."
        f"{extra} Probabilities are estimates, not guarantees."
    )


def comparison_payload(metrics: dict) -> dict:
    m1 = (metrics.get("models") or {}).get("m1_rating") or {}
    m2 = (metrics.get("models") or {}).get("m2_tier") or {}
    m2a = m2.get("with_reviews") or {}
    m2b = m2.get("without_reviews") or {}

    def m1_rows():
        rows = []
        for name, r in (m1.get("candidates") or {}).items():
            tes = r.get("test") or {}
            val = r.get("val") or {}
            rows.append({
                "model": name,
                "selected": name == m1.get("model"),
                "mae_val": _round(val.get("mae"), 4),
                "rmse_val": _round(val.get("rmse"), 4),
                "r2_val": _round(val.get("r2"), 4),
                "mae_test": _round(tes.get("mae"), 4),
                "rmse_test": _round(tes.get("rmse"), 4),
                "r2_test": _round(tes.get("r2"), 4),
            })
        return rows

    def m2_rows(block):
        rows = []
        for name, r in (block.get("candidates") or {}).items():
            tes = r.get("test") or {}
            val = r.get("val") or {}
            rows.append({
                "model": name,
                "selected": name == block.get("model"),
                "accuracy_val": _round(val.get("accuracy"), 4),
                "macro_f1_val": _round(val.get("macro_f1"), 4),
                "accuracy_test": _round(tes.get("accuracy"), 4),
                "macro_f1_test": _round(tes.get("macro_f1"), 4),
                "weighted_f1_test": _round(tes.get("weighted_f1"), 4),
            })
        return rows

    return {
        "source": "ml/artifacts/metrics.json — no new training",
        "protocol": metrics.get("protocol"),
        "seed": metrics.get("seed"),
        "trained_on_sample": metrics.get("trained_on_sample"),
        "m1_rating": {
            "selected": m1.get("model"),
            "selection_metric": m1.get("selection_metric"),
            "features": m1.get("features"),
            "split": {"n_train": m1.get("n_train"), "n_val": m1.get("n_val"), "n_test": m1.get("n_test")},
            "candidates": m1_rows(),
            "best_by": "highest validation R² among candidates; test used once",
        },
        "m2_with_reviews": {
            "selected": m2a.get("model"),
            "selection_metric": m2a.get("selection_metric"),
            "features": m2a.get("features"),
            "candidates": m2_rows(m2a),
            "note": "Reviews is a strong proxy for installs — not the primary dashboard model.",
        },
        "m2_without_reviews": {
            "selected": m2b.get("model"),
            "selection_metric": m2b.get("selection_metric"),
            "features": m2b.get("features"),
            "per_class": ((m2b.get("test_metrics") or {}).get("per_class")),
            "confusion": ((m2b.get("test_metrics") or {}).get("confusion")),
            "candidates": m2_rows(m2b),
            "best_by": "highest validation macro-F1 (class imbalance); test used once",
        },
        "notes": [
            "Candidates were already evaluated during train_models.py. Nothing was retrained for this view.",
            "Accuracy on M2-B is below the majority-class dummy — that is why macro-F1 is the selection metric.",
        ],
    }


class AnomalyIndex:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.total = 0
        self.fitted = False
        self.counts: dict[str, int] = {}

    def build(self, df: pd.DataFrame) -> None:
        from sklearn.ensemble import IsolationForest

        self.total = int(len(df))
        if df.empty:
            self.rows, self.fitted, self.counts = [], False, {}
            return

        work = df.copy()
        work["_log_rev"] = np.log1p(work["reviews"].fillna(0).astype(float))
        work["_log_inst"] = np.log1p(work["installs"].fillna(0).astype(float))
        med_size = float(work["size_mb"].median()) if work["size_mb"].notna().any() else 0.0
        med_rating = float(work["rating"].median()) if work["rating"].notna().any() else 4.0
        X = pd.DataFrame({
            "rating": work["rating"].fillna(med_rating),
            "log_rev": work["_log_rev"],
            "log_inst": work["_log_inst"],
            "size_mb": work["size_mb"].fillna(med_size),
            "price": work["price"].fillna(0.0),
        })
        iso = IsolationForest(n_estimators=80, contamination=0.02, random_state=42, n_jobs=1)
        iso.fit(X)
        raw = iso.score_samples(X)
        iso_score = -raw  # higher = more anomalous
        iso_flag = iso.predict(X) == -1

        rated = work["rating"].dropna()
        q1, q3 = (float(rated.quantile(0.25)), float(rated.quantile(0.75))) if len(rated) >= 20 else (None, None)
        iqr = (q3 - q1) if q1 is not None else None
        size_p99 = float(work["size_mb"].quantile(0.99)) if work["size_mb"].notna().any() else None
        paid = work.loc[work["price"] > 0, "price"]
        price_p99 = float(paid.quantile(0.99)) if len(paid) >= 20 else None
        rev_p95 = float(work["reviews"].quantile(0.95)) if work["reviews"].notna().any() else None

        flagged = []
        counts: dict[str, int] = {}

        def bump(code):
            counts[code] = counts.get(code, 0) + 1

        for idx, (_, r) in enumerate(work.iterrows()):
            reasons = []
            if bool(iso_flag[idx]):
                reasons.append({
                    "code": "isolation_forest",
                    "label": "Isolation Forest",
                    "detail": "Multivariate profile unusual vs the catalog (unsupervised).",
                })
                bump("isolation_forest")
            inst, rating, reviews, size, price = r.get("installs"), r.get("rating"), r.get("reviews"), r.get("size_mb"), r.get("price")
            if pd.notna(inst) and inst >= 1_000_000 and pd.notna(rating) and rating <= 3.5:
                reasons.append({
                    "code": "high_installs_low_rating",
                    "label": "High installs, low rating",
                    "detail": f"Reported install floor {int(inst):,} with rating {float(rating):.2f}.",
                })
                bump("high_installs_low_rating")
            if rev_p95 is not None and pd.notna(reviews) and reviews >= rev_p95 and pd.notna(rating) and rating <= 3.5:
                reasons.append({
                    "code": "high_reviews_low_rating",
                    "label": "High reviews, low rating",
                    "detail": f"{int(reviews):,} reviews with rating {float(rating):.2f}.",
                })
                bump("high_reviews_low_rating")
            if size_p99 is not None and pd.notna(size) and size >= size_p99:
                reasons.append({
                    "code": "extreme_size",
                    "label": "Extreme size",
                    "detail": f"{float(size):.1f} MB is at/above the 99th percentile ({size_p99:.1f} MB).",
                })
                bump("extreme_size")
            if price_p99 is not None and pd.notna(price) and price >= price_p99:
                reasons.append({
                    "code": "unusual_price",
                    "label": "Unusual list price",
                    "detail": f"${float(price):.2f} is at/above the 99th percentile of paid prices.",
                })
                bump("unusual_price")
            if iqr is not None and pd.notna(rating) and (rating < q1 - 1.5 * iqr or rating > q3 + 1.5 * iqr):
                reasons.append({
                    "code": "rating_iqr",
                    "label": "Rating IQR outlier",
                    "detail": f"Rating {float(rating):.2f} outside Tukey fences [{q1 - 1.5 * iqr:.2f}, {q3 + 1.5 * iqr:.2f}].",
                })
                bump("rating_iqr")
            if not reasons:
                continue
            flagged.append({
                "app_id": str(r.get("app_id")),
                "app": r.get("app"),
                "category": r.get("category"),
                "rating": None if pd.isna(rating) else round(float(rating), 2),
                "reviews": int(reviews) if pd.notna(reviews) else 0,
                "installs": None if pd.isna(inst) else int(inst),
                "size_mb": None if pd.isna(size) else round(float(size), 3),
                "price": None if pd.isna(price) else round(float(price), 2),
                "anomaly_score": _round(float(iso_score[idx]), 4),
                "reasons": reasons,
            })

        flagged.sort(key=lambda a: -(a["anomaly_score"] or 0))
        self.rows = flagged
        self.counts = counts
        self.fitted = True

    def query(self, type_code: str | None, page: int, page_size: int) -> dict:
        rows = self.rows
        if type_code:
            rows = [r for r in rows if any(x["code"] == type_code for x in r["reasons"])]
        total = len(rows)
        page = max(1, page)
        page_size = min(max(page_size, 1), 100)
        start = (page - 1) * page_size
        pages = max(1, math.ceil(total / page_size) if total else 1)
        return {
            "total_analyzed": self.total,
            "n_flagged": len(self.rows),
            "n_matching": total,
            "type_counts": self.counts,
            "page": page,
            "page_size": page_size,
            "pages": pages,
            "anomalies": rows[start:start + page_size],
            "disclaimer": NOTES_ANOMALY,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "fitted": self.fitted,
        }


anomaly_index = AnomalyIndex()
_perm_cache: dict | None = None


def permutation_raw_inputs(pipe, df: pd.DataFrame, features: list[str], y_col: str, scoring: str) -> dict:
    """Permutation importance on original (pre-encoding) columns. Cached by caller."""
    from sklearn.inspection import permutation_importance

    sub = df.dropna(subset=[y_col] if y_col != "install_tier" else []).copy()
    if y_col == "install_tier":
        sub = df[df["installs"].notna()].copy()
        from clean import install_tier
        y = sub["installs"].map(install_tier)
        sub = sub[y.notna()]
        y = y.loc[sub.index]
    else:
        y = sub[y_col]
    if len(sub) < 50:
        return {"available": False, "reason": "too few rows"}
    sub = sub.sample(n=min(280, len(sub)), random_state=42)
    y = y.loc[sub.index]
    X = pd.DataFrame({
        "category": sub["category"],
        "size_mb": sub["size_mb"],
        "price": sub["price"].fillna(0.0),
        "price_is_positive": (sub["price"].fillna(0.0) > 0).astype(float),
        "reviews_log": np.log1p(sub["reviews"].fillna(0).astype(float)),
    })
    X = X[features]
    r = permutation_importance(pipe, X, y, n_repeats=2, random_state=42, scoring=scoring, n_jobs=1)
    items = []
    for i, name in enumerate(features):
        items.append({
            "feature": name,
            "importance_mean": _round(float(r.importances_mean[i]), 5),
            "importance_std": _round(float(r.importances_std[i]), 5),
        })
    items.sort(key=lambda d: -abs(d["importance_mean"] or 0))
    return {
        "available": True,
        "n_rows": int(len(sub)),
        "n_repeats": 2,
        "scoring": scoring,
        "features": items,
        "note": "Permutation of raw inputs on a 280-row subsample. Not causal.",
    }
