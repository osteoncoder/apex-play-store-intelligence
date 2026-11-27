#!/usr/bin/env python3
"""Measured category, market, and rule-based insight summaries for APEX."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd


INSTALL_TIERS = ("Under 10K", "10K-1M", "1M-100M", "100M+")
RATING_HIST_EDGES = np.arange(1.0, 5.01, 0.5)
TOP_RATED_MIN_REVIEWS = 50
MARKET_TOP_RATED_MIN_APPS = 30

NOTES = [
    "This catalog is a static snapshot, not live Play Store monitoring.",
    "Install values are reported band lower bounds, not exact downloads.",
    "Listed price is a price tag, not observed revenue.",
]


def _column(df: pd.DataFrame, name: str, default=np.nan) -> pd.Series:
    if name in df.columns:
        return pd.to_numeric(df[name], errors="coerce") if name not in ("category", "type", "install_tier") else df[name]
    return pd.Series(default, index=df.index)


def _number(value, digits: int | None = None):
    if value is None or pd.isna(value):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result):
        return None
    if digits is not None:
        result = round(result, digits)
    return result


def _integer(value) -> int:
    number = _number(value)
    return int(number) if number is not None else 0


def _clean_categories(df: pd.DataFrame) -> pd.Series:
    categories = _column(df, "category", "").astype("string").str.strip()
    return categories.mask(categories.eq(""))


def _type_counts(df: pd.DataFrame) -> tuple[int, int, int]:
    types = _column(df, "type", "").astype("string").str.strip().str.casefold()
    if "type" not in df.columns and "price" in df.columns:
        price = _column(df, "price")
        types = pd.Series(
            np.select(
                [price.gt(0), price.eq(0)],
                ["paid", "free"],
                default="unknown",
            ),
            index=df.index,
            dtype="string",
        )
    unknown = ~types.isin(("free", "paid"))
    return int(types.eq("free").sum()), int(types.eq("paid").sum()), int(unknown.sum())


def _stats(df: pd.DataFrame) -> dict:
    rating = _column(df, "rating")
    installs = _column(df, "installs")
    reviews = _column(df, "reviews", 0).fillna(0)
    free_count, paid_count, unknown_count = _type_counts(df)
    n = len(df)
    rated = rating.dropna()
    return {
        "n_apps": int(n),
        "n_rated": int(len(rated)),
        "avg_rating": _number(rated.mean(), 3) if len(rated) else None,
        "median_rating": _number(rated.median(), 3) if len(rated) else None,
        "sum_installs": _integer(installs.sum(min_count=1)),
        "sum_reviews": _integer(reviews.sum()),
        "free_count": free_count,
        "paid_count": paid_count,
        "unknown_type_count": unknown_count,
        "free_share": _number(free_count / n, 4) if n else None,
        "paid_share": _number(paid_count / n, 4) if n else None,
    }


def category_rows(df: pd.DataFrame) -> list[dict]:
    """Return category aggregates sorted by listing count, with deterministic ranks."""
    if df.empty or "category" not in df.columns:
        return []

    frame = pd.DataFrame(
        {
            "category": _clean_categories(df),
            "rating": _column(df, "rating"),
            "installs": _column(df, "installs"),
            "reviews": _column(df, "reviews", 0).fillna(0),
            "type": _column(df, "type", "").astype("string").str.strip().str.casefold(),
        },
        index=df.index,
    )
    if "type" not in df.columns and "price" in df.columns:
        price = _column(df, "price")
        frame["type"] = np.select(
            [price.gt(0), price.eq(0)], ["paid", "free"], default="unknown"
        )
    frame = frame.dropna(subset=["category"])
    if frame.empty:
        return []

    grouped = frame.groupby("category", sort=False, observed=True)
    rows = []
    for category, group in grouped:
        stats = _stats(group)
        rows.append(
            {
                "category": str(category),
                **stats,
                "avg_installs": _number(group["installs"].mean(), 2),
                "avg_reviews": _number(group["reviews"].mean(), 2),
            }
        )

    rows.sort(key=lambda row: (-row["n_apps"], row["category"].casefold()))
    for rank, row in enumerate(rows, start=1):
        row["rank_by_count"] = rank
    rated_rows = sorted(
        (row for row in rows if row["avg_rating"] is not None),
        key=lambda row: (-row["avg_rating"], row["category"].casefold()),
    )
    for rank, row in enumerate(rated_rows, start=1):
        row["rank_by_avg_rating"] = rank
    for row in rows:
        row.setdefault("rank_by_avg_rating", None)
    return rows


def _app_rows(df: pd.DataFrame, limit: int, *, sort_by: str, ascending: bool = False) -> list[dict]:
    if df.empty:
        return []
    work = df.copy()
    if sort_by not in work:
        return []
    work[sort_by] = pd.to_numeric(work[sort_by], errors="coerce")
    work = work.dropna(subset=[sort_by]).sort_values(
        [sort_by], ascending=ascending, kind="mergesort", na_position="last"
    ).head(limit)
    out = []
    for row in work.to_dict("records"):
        out.append(
            {
                "app_id": None if pd.isna(row.get("app_id")) else str(row.get("app_id")),
                "app": str(row.get("app") or ""),
                "category": str(row.get("category") or ""),
                "rating": _number(row.get("rating"), 2),
                "reviews": _integer(row.get("reviews")),
                "installs": None if _number(row.get("installs")) is None else _integer(row.get("installs")),
            }
        )
    return out


def _histogram(values: pd.Series, edges: np.ndarray, *, digits: int = 1) -> dict:
    numbers = pd.to_numeric(values, errors="coerce").dropna().to_numpy(dtype=float)
    counts, _ = np.histogram(numbers, bins=edges)
    labels = [
        f"{left:.{digits}f}-{right:.{digits}f}"
        for left, right in zip(edges[:-1], edges[1:])
    ]
    return {"labels": labels, "counts": [int(count) for count in counts]}


def _rating_histogram(values: pd.Series) -> dict:
    result = _histogram(values, RATING_HIST_EDGES)
    result["counts"][-1] += int(
        pd.to_numeric(values, errors="coerce").eq(RATING_HIST_EDGES[-1]).sum()
    )
    return result


def _ordered_tiers(df: pd.DataFrame) -> dict[str, int]:
    if "install_tier" not in df.columns:
        return {}
    counts = _column(df, "install_tier").value_counts()
    return {tier: int(counts.get(tier, 0)) for tier in INSTALL_TIERS}


def _binned_relation(x: pd.Series, y: pd.Series, *, bins: int = 10) -> list[dict]:
    x_num = pd.to_numeric(x, errors="coerce")
    y_num = pd.to_numeric(y, errors="coerce")
    pair = pd.DataFrame({"x": x_num, "y": y_num}).dropna()
    if len(pair) < 2:
        return []
    try:
        groups = pd.qcut(pair["x"], q=min(bins, pair["x"].nunique()), duplicates="drop")
    except ValueError:
        return []
    grouped = pair.groupby(groups, observed=True)
    return [
        {"x": _number(row["x"], 3), "y": _number(row["y"], 3), "n": int(row["n"])}
        for _, row in grouped.agg(x=("x", "mean"), y=("y", "mean"), n=("y", "size")).iterrows()
    ]


def _price_histogram(values: pd.Series) -> dict:
    paid = pd.to_numeric(values, errors="coerce").dropna()
    paid = paid[paid > 0]
    if paid.empty:
        return {"labels": [], "counts": []}
    n_bins = min(10, int(paid.nunique()))
    groups = pd.cut(paid, bins=n_bins, include_lowest=True, duplicates="drop")
    counts = groups.value_counts().sort_index()
    return {
        "labels": [str(interval) for interval in counts.index],
        "counts": [int(count) for count in counts.to_numpy()],
    }


def _pearson_pair(frame: pd.DataFrame, left: str, right: str, label: str) -> dict:
    pair = frame[[left, right]].apply(pd.to_numeric, errors="coerce").dropna()
    corr = pair[left].corr(pair[right]) if len(pair) >= 2 else np.nan
    return {"feature": label, "r": _number(corr, 4), "n": int(len(pair))}


def category_detail(df: pd.DataFrame, name: str) -> dict | None:
    """Summarize one category against the full frame and list its leaders."""
    categories = _clean_categories(df)
    matches = categories.str.casefold().eq(str(name).strip().casefold()).fillna(False)
    if not matches.any():
        return None
    selected = df.loc[matches].copy()
    category_name = str(_clean_categories(selected).iloc[0])
    stats = _stats(selected)
    overall = _stats(df)
    total = overall["n_apps"]
    vs_overall = {
        "apps_share": _number(stats["n_apps"] / total, 4) if total else None,
        "rating_delta": (
            _number(stats["avg_rating"] - overall["avg_rating"], 3)
            if stats["avg_rating"] is not None and overall["avg_rating"] is not None
            else None
        ),
    }
    reviews = _column(selected, "reviews", 0).fillna(0)
    rated = selected.loc[
        _column(selected, "rating").notna()
        & reviews.ge(TOP_RATED_MIN_REVIEWS)
    ]
    rating = _column(selected, "rating")
    histogram = _rating_histogram(rating)
    return {
        "category": category_name,
        "stats": stats,
        "overall": overall,
        "vs_overall": vs_overall,
        "rating_histogram": histogram,
        "install_tiers": _ordered_tiers(selected),
        "top_rated_min_reviews": TOP_RATED_MIN_REVIEWS,
        "top_rated": _app_rows(rated, 10, sort_by="rating"),
        "most_reviewed": _app_rows(selected, 10, sort_by="reviews"),
        "notes": [
            "Average rating excludes unrated apps.",
            "Highest-rated list requires at least 50 reviews.",
            "Install totals are reported band lower bounds.",
        ],
    }


def market_snapshot(df: pd.DataFrame) -> dict:
    """Build the filtered market payload consumed by the market dashboard."""
    stats = _stats(df)
    cats = category_rows(df)
    rating = _column(df, "rating")
    reviews = _column(df, "reviews", 0).fillna(0)
    installs = _column(df, "installs")
    size = _column(df, "size_mb")
    price = _column(df, "price")
    types = _column(df, "type", "").astype("string").str.strip().str.casefold()
    if "type" not in df.columns and "price" in df.columns:
        types = pd.Series(
            np.select([price.gt(0), price.eq(0)], ["paid", "free"], default="unknown"),
            index=df.index,
            dtype="string",
        )

    free_ratings = rating[types.eq("free")].dropna()
    paid_ratings = rating[types.eq("paid")].dropna()
    paid_prices = price[price.gt(0)].dropna()
    pricing = {
        "paid_count": int(types.eq("paid").sum()),
        "avg_paid_price": _number(paid_prices.mean(), 2) if len(paid_prices) else None,
        "median_paid_price": _number(paid_prices.median(), 2) if len(paid_prices) else None,
        "free_avg_rating": _number(free_ratings.mean(), 3) if len(free_ratings) else None,
        "paid_avg_rating": _number(paid_ratings.mean(), 3) if len(paid_ratings) else None,
        "ttest": {
            "delta_paid_minus_free": (
                _number(paid_ratings.mean() - free_ratings.mean(), 3)
                if len(paid_ratings) and len(free_ratings)
                else None
            ),
            "n_paid_rated": int(len(paid_ratings)),
            "n_free_rated": int(len(free_ratings)),
        },
        "price_histogram": _price_histogram(price),
        "price_vs_rating": _binned_relation(
            price.where(price.gt(0)), rating, bins=10
        ),
    }

    rated_by_category = [
        {
            "category": row["category"],
            "avg_rating": row["avg_rating"],
            "n_rated": row["n_rated"],
        }
        for row in cats
        if row["avg_rating"] is not None
    ]
    size_by_category = []
    if len(df) and "category" in df.columns:
        category_frame = pd.DataFrame(
            {"category": _clean_categories(df), "size_mb": size},
            index=df.index,
        ).dropna(subset=["category", "size_mb"])
        if not category_frame.empty:
            grouped_size = category_frame.groupby("category", observed=True)["size_mb"].mean()
            size_by_category = [
                {"category": str(category), "avg_size_mb": _number(value, 3)}
                for category, value in grouped_size.sort_values(ascending=False).items()
            ]

    comp_frame = pd.DataFrame(
        {
            "category": _clean_categories(df),
            "rating": rating,
            "reviews": reviews,
            "installs": installs,
        },
        index=df.index,
    )
    gaps = comp_frame[
        comp_frame["installs"].ge(1_000_000)
        & comp_frame["rating"].notna()
        & comp_frame["rating"].le(3.5)
    ]
    gaps = gaps.sort_values(["installs", "reviews"], ascending=[False, False], kind="mergesort")
    gaps_df = df.loc[gaps.index]

    return {
        **stats,
        "n_categories": int(_clean_categories(df).nunique()),
        "category_distribution": cats,
        "install_tiers": _ordered_tiers(df),
        "pricing": pricing,
        "ratings": {
            "histogram": _rating_histogram(rating),
            "by_category": rated_by_category,
            "rating_vs_log_reviews": _binned_relation(np.log1p(reviews.clip(lower=0)), rating),
        },
        "size": {
            "histogram": _histogram(size, np.linspace(0, max(1.0, _number(size.max(), 1) or 1.0), 11)),
            "size_vs_rating": _binned_relation(size, rating),
            "avg_by_category": size_by_category,
        },
        "competition": {
            "most_crowded": cats[:12],
            "highest_avg_rating": [
                row for row in sorted(
                    (row for row in cats if row["n_rated"] >= MARKET_TOP_RATED_MIN_APPS),
                    key=lambda row: (-row["avg_rating"], row["category"].casefold()),
                )[:12]
            ],
            "high_installs_low_rating": _app_rows(gaps_df, 20, sort_by="installs"),
            "high_installs_low_rating_rule": (
                "Apps with at least 1,000,000 reported install-floor units and rating at or below 3.5; "
                "install values are band lower bounds."
            ),
        },
        "notes": NOTES,
    }


def generate_insights(df: pd.DataFrame) -> dict:
    """Generate transparent, descriptive insights from the current catalog."""
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    base = {
        "engine": "APEX descriptive Pandas rules (not generative AI)",
        "generated_at": generated_at,
        "notes": NOTES,
        "key_insights": [],
        "category_intelligence": [],
        "opportunities": [],
        "statistical_findings": [],
        "recommendations": [],
        "is_empty": df.empty,
    }
    if df.empty:
        return base

    stats = _stats(df)
    cats = category_rows(df)
    key_insights = []
    if stats["avg_rating"] is not None:
        key_insights.append(
            {
                "id": "catalog-average-rating",
                "title": "Average catalog rating",
                "body": (
                    f"The mean rating is {stats['avg_rating']:.2f} / 5 across "
                    f"{stats['n_rated']:,} rated apps; unrated listings are excluded."
                ),
            }
        )
    key_insights.append(
        {
            "id": "catalog-app-count",
            "title": "Catalog coverage",
            "body": f"The active snapshot contains {stats['n_apps']:,} cleaned app listings.",
        }
    )
    if cats:
        largest = cats[0]
        key_insights.append(
            {
                "id": "largest-category",
                "title": "Largest category",
                "body": f"{largest['category']} has the most listings ({largest['n_apps']:,}).",
            }
        )

    category_intelligence = []
    if cats:
        category_intelligence.append(
            {
                "id": "category-concentration",
                "title": "Category concentration",
                "body": "Category counts describe this catalog snapshot and do not measure market demand.",
            }
        )
    rated_cats = [
        row for row in cats
        if row["n_rated"] >= MARKET_TOP_RATED_MIN_APPS and row["avg_rating"] is not None
    ]
    if rated_cats:
        highest = max(rated_cats, key=lambda row: (row["avg_rating"], row["category"]))
        category_intelligence.append(
            {
                "id": "highest-rated-category",
                "title": "Highest-rated established category",
                "body": (
                    f"{highest['category']} has the highest mean rating "
                    f"({highest['avg_rating']:.2f}) among categories with at least "
                    f"{MARKET_TOP_RATED_MIN_APPS} rated apps."
                ),
            }
        )

    opportunities = []
    reviews = _column(df, "reviews", 0).fillna(0)
    rating = _column(df, "rating")
    installs = _column(df, "installs")
    if {"app", "category", "rating", "installs"}.issubset(df.columns):
        candidate = df[
            rating.notna()
            & reviews.ge(TOP_RATED_MIN_REVIEWS)
            & installs.ge(1_000_000)
        ]
        if not candidate.empty:
            opportunities.append(
                {
                    "id": "high-reach-reviewed-apps",
                    "title": "High-reach, reviewed apps",
                    "body": (
                        "Listings with at least 50 reviews and 1,000,000 reported install-floor units; "
                        "these thresholds are descriptive, not a forecast."
                    ),
                    "apps": _app_rows(candidate, 10, sort_by="installs"),
                }
            )
    opportunity_categories = [
        row for row in cats
        if row["n_apps"] >= 30
        and row["avg_rating"] is not None
        and row["avg_rating"] < 4.0
    ]
    if opportunity_categories:
        opportunities.append(
            {
                "id": "categories-below-four",
                "title": "Categories with room to investigate",
                "body": "These categories have at least 30 listings and a mean rating below 4.0.",
                "categories": [
                    {
                        "category": row["category"],
                        "n_apps": row["n_apps"],
                        "avg_rating": row["avg_rating"],
                    }
                    for row in sorted(
                        opportunity_categories,
                        key=lambda row: (row["avg_rating"], row["category"].casefold()),
                    )[:10]
                ],
            }
        )

    numeric = pd.DataFrame(
        {
            "rating": rating,
            "log1p(reviews)": np.log1p(reviews.clip(lower=0)),
            "log1p(installs)": np.log1p(installs.clip(lower=0)),
            "size_mb": _column(df, "size_mb"),
            "price": _column(df, "price"),
        },
        index=df.index,
    )
    pairs = [
        _pearson_pair(numeric, "rating", "log1p(reviews)", "Rating vs log1p(reviews)"),
        _pearson_pair(numeric, "rating", "log1p(installs)", "Rating vs log1p(installs)"),
        _pearson_pair(numeric, "rating", "size_mb", "Rating vs size (MB)"),
        _pearson_pair(numeric, "rating", "price", "Rating vs listed price"),
    ]
    statistical_findings = [
        {
            "id": "pairwise-associations",
            "title": "Pairwise associations",
            "body": (
                "Pearson correlations are descriptive associations on pairwise-complete rows; "
                "they do not imply causation."
            ),
            "pairs": pairs,
        }
    ]
    recommendations = [
        {
            "id": "snapshot-limits",
            "title": "Interpret the snapshot carefully",
            "body": (
                "The source is cross-sectional. Install figures are band lower bounds, "
                "price is not revenue, and correlations do not establish causes."
            ),
        }
    ]
    if stats["n_rated"] < stats["n_apps"]:
        recommendations.append(
            {
                "id": "unrated-listings",
                "title": "Keep unrated listings separate",
                "body": (
                    f"{stats['n_apps'] - stats['n_rated']:,} listings have no valid rating; "
                    "rating averages and comparisons exclude them."
                ),
            }
        )

    base.update(
        {
            "key_insights": key_insights,
            "category_intelligence": category_intelligence,
            "opportunities": opportunities,
            "statistical_findings": statistical_findings,
            "recommendations": recommendations,
        }
    )
    return base
