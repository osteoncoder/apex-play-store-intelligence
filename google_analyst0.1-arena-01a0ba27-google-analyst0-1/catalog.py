#!/usr/bin/env python3
"""
catalog.py — in-memory Play Store catalog for App Explorer / details / compare.

Loaded once at API startup from data/apps.json (the same payload the dashboard
fetches). Optional enrichment from the raw sample CSV adds Content Rating and
the Play package id when those columns exist — never invented.

App identifiers are deterministic FNV-1a hashes of the cleaned identity fields
(the same tuple clean.py uses to drop exact duplicates).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from clean import install_tier

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
APPS_JSON = DATA / "apps.json"
APPS_CLEANED = DATA / "apps_cleaned.csv"
RAW_CANDIDATES = (
    DATA / "raw" / "playstore_full.csv",
    DATA / "playstore_sample.csv",
    DATA / "play_store.csv",
)

SORT_FIELDS = {
    "rating": "rating",
    "installs": "installs",
    "reviews": "reviews",
    "size": "size_mb",
    "size_mb": "size_mb",
    "name": "app",
    "app": "app",
    "price": "price",
}


def fnv1a64_hex(text: str) -> str:
    h = 14695981039346656037
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 1099511628211) % (1 << 64)
    return f"{h:016x}"


def _fmt_num(v, digits: int) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)) or pd.isna(v):
        return ""
    return f"{float(v):.{digits}f}"


def identity_key(row: dict) -> str:
    reviews = row.get("reviews")
    try:
        reviews_s = str(int(reviews)) if reviews is not None and not pd.isna(reviews) else "0"
    except (TypeError, ValueError):
        reviews_s = "0"
    installs = row.get("installs")
    try:
        installs_s = (
            str(int(installs))
            if installs is not None and not (isinstance(installs, float) and not math.isfinite(installs)) and not pd.isna(installs)
            else ""
        )
    except (TypeError, ValueError):
        installs_s = ""
    return "|".join(
        [
            str(row.get("app") or ""),
            str(row.get("category") or ""),
            _fmt_num(row.get("rating"), 2),
            reviews_s,
            installs_s,
            _fmt_num(row.get("size_mb"), 3),
            _fmt_num(row.get("price"), 2),
        ]
    )


def make_app_id(row: dict) -> str:
    return fnv1a64_hex(identity_key(row))


def _json_num(v, digits=None):
    if v is None or (isinstance(v, float) and not math.isfinite(v)) or pd.isna(v):
        return None
    n = float(v)
    if digits is not None:
        n = round(n, digits)
    if n == int(n) and digits is None:
        return int(n)
    return n


def _json_int(v):
    if v is None or (isinstance(v, float) and not math.isfinite(v)) or pd.isna(v):
        return None
    return int(v)


class Catalog:
    def __init__(self) -> None:
        self.df = pd.DataFrame()
        self.source = None
        self.is_sample = False
        self.report: dict = {}
        self.by_id: dict[str, int] = {}
        self.cat_stats: dict[str, dict] = {}
        self.insights_cache: dict | None = None
        self.dataset_key = "apex"

    def loaded(self) -> bool:
        return not self.df.empty

    def _finalize_frame(self, df: pd.DataFrame, *, enrich: bool) -> pd.DataFrame:
        for col in ("rating", "reviews", "installs", "size_mb", "price"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        if "reviews" in df.columns:
            df["reviews"] = df["reviews"].fillna(0).astype(np.int64)
        elif len(df):
            df["reviews"] = 0
        if "type" not in df.columns:
            df["type"] = np.where(df["price"] > 0, "Paid", np.where(df["price"].isna(), "Unknown", "Free"))
        df["app"] = df["app"].astype(str)
        df["category"] = df["category"].astype(str)
        if "last_updated" not in df.columns:
            df["last_updated"] = None
        if "installs" in df.columns:
            df["install_tier"] = df["installs"].map(install_tier)
        else:
            df["install_tier"] = None
        if enrich:
            df = self._enrich_raw_fields(df)
        if "content_rating" not in df.columns:
            df["content_rating"] = None
        if "package_id" not in df.columns:
            df["package_id"] = None
        if "app_id" not in df.columns:
            df["app_id"] = [make_app_id(r) for r in df.to_dict("records")]
        df = self._dedupe_ids(df)
        return df.reset_index(drop=True)

    def load(self) -> None:
        payload = self._read_payload()
        rows = payload.get("rows") or []
        df = pd.DataFrame(rows)
        if df.empty:
            raise FileNotFoundError("apps.json has no rows — run: python clean.py")
        self.df = self._finalize_frame(df, enrich=True)
        self.source = payload.get("source")
        self.is_sample = bool(payload.get("is_sample"))
        self.report = payload.get("report") or {}
        self.dataset_key = "apex"
        self.by_id = {aid: i for i, aid in enumerate(self.df["app_id"].tolist())}
        self._build_cat_stats()

    @classmethod
    def from_frame(cls, df: pd.DataFrame, *, source: str, is_sample: bool,
                   report: dict | None, dataset_key: str) -> "Catalog":
        """In-memory catalog for a user upload. Does not replace the APEX default."""
        c = cls()
        if df is None or df.empty:
            raise ValueError("cleaned frame is empty")
        c.df = c._finalize_frame(df.copy(), enrich=False)
        c.source = source
        c.is_sample = is_sample
        c.report = report or {}
        c.dataset_key = dataset_key
        c.by_id = {aid: i for i, aid in enumerate(c.df["app_id"].tolist())}
        c._build_cat_stats()
        return c

    def _read_payload(self) -> dict:
        if APPS_JSON.exists():
            return json.loads(APPS_JSON.read_text(encoding="utf-8"))
        if APPS_CLEANED.exists():
            df = pd.read_csv(APPS_CLEANED)
            return {
                "source": str(APPS_CLEANED.relative_to(ROOT)).replace("\\", "/"),
                "is_sample": True,
                "rows": df.to_dict("records"),
                "report": {},
            }
        raise FileNotFoundError("No catalog file — run: python clean.py")

    def _enrich_raw_fields(self, df: pd.DataFrame) -> pd.DataFrame:
        """Attach Content Rating / App Id from the raw scrape when present."""
        df = df.copy()
        df["content_rating"] = None
        df["package_id"] = None
        raw_path = next((p for p in RAW_CANDIDATES if p.exists()), None)
        if raw_path is None:
            return df
        try:
            header = pd.read_csv(raw_path, nrows=0)
        except Exception:
            return df
        cols = list(header.columns)
        need = [c for c in ("App Name", "App", "Category", "Content Rating", "App Id", "Rating Count", "Reviews") if c in cols]
        if "Content Rating" not in need and "App Id" not in need:
            return df
        usecols = list(dict.fromkeys(need))
        try:
            raw = pd.read_csv(raw_path, usecols=usecols)
        except Exception:
            return df

        name_col = "App Name" if "App Name" in raw.columns else ("App" if "App" in raw.columns else None)
        if name_col is None or "Category" not in raw.columns:
            return df
        rev_col = "Rating Count" if "Rating Count" in raw.columns else ("Reviews" if "Reviews" in raw.columns else None)
        raw = raw.copy()
        raw["_k_app"] = raw[name_col].astype(str).str.strip()
        raw["_k_cat"] = raw["Category"].astype(str).str.strip()
        if rev_col:
            raw["_k_rev"] = pd.to_numeric(raw[rev_col], errors="coerce").fillna(0).astype(np.int64)
        else:
            raw["_k_rev"] = 0
        keep = ["_k_app", "_k_cat", "_k_rev"]
        if "Content Rating" in raw.columns:
            keep.append("Content Rating")
        if "App Id" in raw.columns:
            keep.append("App Id")
        raw = raw[keep].drop_duplicates(subset=["_k_app", "_k_cat", "_k_rev"], keep="first")

        left = df[["app", "category", "reviews"]].copy()
        left["_row"] = np.arange(len(left))
        merged = left.merge(
            raw,
            left_on=["app", "category", "reviews"],
            right_on=["_k_app", "_k_cat", "_k_rev"],
            how="left",
        )
        merged = merged.drop_duplicates(subset=["_row"], keep="first").sort_values("_row")
        if "Content Rating" in merged.columns:
            cr = merged["Content Rating"].where(merged["Content Rating"].notna(), None).tolist()
            df["content_rating"] = [None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v) for v in cr]
        if "App Id" in merged.columns:
            pk = merged["App Id"].where(merged["App Id"].notna(), None).tolist()
            df["package_id"] = [None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v) for v in pk]
        return df

    def _dedupe_ids(self, df: pd.DataFrame) -> pd.DataFrame:
        dup = df["app_id"].duplicated(keep=False)
        if not dup.any():
            return df
        counts: dict[str, int] = {}
        ids = df["app_id"].tolist()
        for i, aid in enumerate(ids):
            if not dup.iloc[i]:
                continue
            n = counts.get(aid, 0) + 1
            counts[aid] = n
            ids[i] = f"{aid}-{n}"
        df = df.copy()
        df["app_id"] = ids
        return df

    def _build_cat_stats(self) -> None:
        from intel import category_rows
        rows = category_rows(self.df)
        self.cat_stats = {r["category"]: r for r in rows}

    def category_table(self) -> list[dict]:
        from intel import category_rows
        return category_rows(self.df)

    def category_detail(self, name: str) -> dict | None:
        from intel import category_detail
        return category_detail(self.df, name)

    def market(self, **filters) -> dict:
        from intel import market_snapshot
        df = self._filtered(**{k: v for k, v in filters.items() if k in (
            "q", "category", "rating_min", "rating_max", "installs_min", "installs_max", "app_type",
        )})
        snap = market_snapshot(df)
        snap["source"] = self.source
        snap["is_sample"] = self.is_sample
        snap["unfiltered_n"] = int(len(self.df))
        return snap

    def generate_insights(self) -> dict:
        from intel import generate_insights
        payload = generate_insights(self.df)
        payload["source"] = self.source
        payload["is_sample"] = self.is_sample
        self.insights_cache = payload
        return payload

    def record(self, idx: int) -> dict:
        r = self.df.iloc[idx]
        return self._serialize(r)

    def _serialize(self, r: pd.Series, compact: bool = False) -> dict:
        d = {
            "app_id": str(r["app_id"]),
            "app": r["app"],
            "category": r["category"],
            "rating": _json_num(r.get("rating"), 2),
            "reviews": _json_int(r.get("reviews")) if pd.notna(r.get("reviews")) else 0,
            "installs": _json_int(r.get("installs")),
            "install_tier": None if pd.isna(r.get("install_tier")) else r.get("install_tier"),
            "size_mb": _json_num(r.get("size_mb"), 3),
            "price": _json_num(r.get("price"), 2),
            "type": r.get("type") if pd.notna(r.get("type")) else "Unknown",
            "last_updated": None if pd.isna(r.get("last_updated")) else str(r.get("last_updated")),
            "content_rating": None if pd.isna(r.get("content_rating")) else r.get("content_rating"),
            "package_id": None if pd.isna(r.get("package_id")) else r.get("package_id"),
        }
        if compact:
            return d
        return d

    def categories(self) -> list[dict]:
        rows = sorted(self.cat_stats.values(), key=lambda x: (-x["n_apps"], x["category"]))
        return rows

    def _filtered(self, *, q=None, category=None, rating_min=None, rating_max=None,
                  installs_min=None, installs_max=None, app_type=None) -> pd.DataFrame:
        df = self.df
        if q:
            needle = str(q).strip().lower()
            if needle:
                df = df[df["app"].str.lower().str.contains(needle, regex=False, na=False)]
        if category:
            cat = str(category).strip()
            if cat and cat.lower() not in ("all", "*"):
                df = df[df["category"].str.casefold() == cat.casefold()]
        if rating_min is not None:
            df = df[df["rating"].notna() & (df["rating"] >= rating_min)]
        if rating_max is not None:
            df = df[df["rating"].notna() & (df["rating"] <= rating_max)]
        if installs_min is not None:
            df = df[df["installs"].notna() & (df["installs"] >= installs_min)]
        if installs_max is not None:
            df = df[df["installs"].notna() & (df["installs"] <= installs_max)]
        if app_type:
            t = str(app_type).strip().title()
            if t in ("Free", "Paid", "Unknown"):
                df = df[df["type"] == t]
        return df

    def _sorted(self, df: pd.DataFrame, sort: str | None, order: str | None) -> pd.DataFrame:
        field = SORT_FIELDS.get((sort or "installs").lower(), "installs")
        asc = (order or "desc").lower() == "asc"
        if field not in df.columns:
            field = "installs"
        na_pos = "last"
        return df.sort_values(field, ascending=asc, na_position=na_pos, kind="mergesort")

    def list_apps(self, **kwargs) -> dict:
        page = max(1, int(kwargs.pop("page", 1) or 1))
        page_size = int(kwargs.pop("page_size", 25) or 25)
        page_size = min(max(page_size, 1), 100)
        sort = kwargs.pop("sort", "installs")
        order = kwargs.pop("order", "desc")
        filtered = self._filtered(**kwargs)
        total = int(len(filtered))
        ordered = self._sorted(filtered, sort, order)
        start = (page - 1) * page_size
        chunk = ordered.iloc[start:start + page_size]
        pages = max(1, math.ceil(total / page_size)) if total else 1
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
            "sort": SORT_FIELDS.get((sort or "installs").lower(), "installs"),
            "order": "asc" if (order or "desc").lower() == "asc" else "desc",
            "apps": [self._serialize(r) for _, r in chunk.iterrows()],
        }

    def search(self, q: str, limit: int = 12) -> list[dict]:
        limit = min(max(int(limit or 12), 1), 30)
        needle = (q or "").strip()
        if not needle:
            return []
        df = self._filtered(q=needle)
        df = self._sorted(df, "installs", "desc").head(limit)
        return [self._serialize(r) for _, r in df.iterrows()]

    def get(self, app_id: str) -> dict | None:
        idx = self.by_id.get(app_id)
        if idx is None:
            return None
        app = self.record(idx)
        cat = app["category"]
        bench = dict(self.cat_stats.get(cat) or {})
        rating = app["rating"]
        if rating is not None and bench.get("n_rated"):
            same = self.df[self.df["category"] == cat]
            rated = same["rating"].dropna()
            n_le = int((rated <= rating).sum())
            n_gt = int((rated > rating).sum())
            bench["app_rating"] = rating
            bench["rating_percentile"] = round(100.0 * n_le / len(rated), 1)
            bench["rank_by_rating"] = n_gt + 1
            bench["rank_of"] = int(len(rated))
        else:
            bench["app_rating"] = rating
            bench["rating_percentile"] = None
            bench["rank_by_rating"] = None
            bench["rank_of"] = bench.get("n_rated")
        return {
            "app": app,
            "category_benchmark": bench,
            "similar": self.similar(app_id, 8),
        }

    def similar(self, app_id: str, n: int = 8) -> list[dict]:
        idx = self.by_id.get(app_id)
        if idx is None:
            return []
        target = self.df.iloc[idx]
        pool = self.df[(self.df["category"] == target["category"]) & (self.df["app_id"] != app_id)].copy()
        if pool.empty:
            return []

        def closeness(series, value, scale):
            if value is None or (isinstance(value, float) and not math.isfinite(value)) or pd.isna(value):
                return pd.Series(0.0, index=series.index)
            s = series.astype(float)
            scale = scale if scale and scale > 0 else 1.0
            return (1.0 - (s - float(value)).abs() / scale).clip(lower=0.0).fillna(0.0)

        r_scale = 4.0
        inst_t = target["installs"]
        inst_log = np.log1p(pool["installs"].fillna(0).astype(float))
        tgt_log = 0.0 if pd.isna(inst_t) else math.log1p(float(inst_t))
        inst_scale = float(inst_log.std() or 1.0)
        size_scale = float(pool["size_mb"].std() or 1.0)

        score = (
            0.50 * closeness(pool["rating"], target["rating"], r_scale)
            + 0.30 * (1.0 - (inst_log - tgt_log).abs() / inst_scale).clip(lower=0.0).fillna(0.0)
            + 0.20 * closeness(pool["size_mb"], target["size_mb"], size_scale)
        )
        pool = pool.assign(_score=score).sort_values("_score", ascending=False, kind="mergesort").head(n)
        out = []
        for _, r in pool.iterrows():
            item = self._serialize(r)
            item["similarity"] = round(float(r["_score"]), 3)
            out.append(item)
        return out

    def compare(self, ids: list[str]) -> dict:
        apps = []
        missing = []
        for i in ids:
            idx = self.by_id.get(i)
            if idx is None:
                missing.append(i)
            else:
                rec = self.record(idx)
                rec["category_avg_rating"] = (self.cat_stats.get(rec["category"]) or {}).get("avg_rating")
                rec["rating_vs_category"] = None
                if rec["rating"] is not None and rec["category_avg_rating"] is not None:
                    rec["rating_vs_category"] = round(rec["rating"] - rec["category_avg_rating"], 3)
                apps.append(rec)
        insights = _compare_insights(apps)
        return {"apps": apps, "missing_ids": missing, "insights": insights}


def _compare_insights(apps: list[dict]) -> list[dict]:
    """Per-metric leaders — never an overall winner."""
    if len(apps) < 2:
        return []
    insights = []

    def leaders(key, label, missing_note, prefer="max", relative=None):
        scored = []
        for a in apps:
            v = a.get(key) if relative is None else a.get(relative)
            if v is None:
                continue
            scored.append((v, a))
        if not scored:
            insights.append({"metric": label, "status": "unavailable", "detail": missing_note})
            return
        best_v = max(s[0] for s in scored) if prefer == "max" else min(s[0] for s in scored)
        names = [a["app"] for v, a in scored if v == best_v]
        rest = ", ".join(f"{a['app']} ({v})" for v, a in scored)
        word = "highest" if prefer == "max" else "smallest"
        insights.append({
            "metric": label,
            "status": "ok",
            "leaders": names,
            "value": best_v,
            "detail": f"{' and '.join(names)} {word} on {label.lower()}. Values: {rest}.",
        })

    leaders("rating", "Rating", "No selected app has a valid rating.")
    leaders("installs", "Reported installs", "No selected app has a reported installs bound.")
    leaders("reviews", "Review count", "No selected app has a review count.")
    leaders("size_mb", "App size", "No selected app has a known size.", prefer="min")
    leaders("rating_vs_category", "Rating vs category average",
            "No selected app has both a rating and a category average.",
            relative="rating_vs_category")
    return insights


catalog = Catalog()
