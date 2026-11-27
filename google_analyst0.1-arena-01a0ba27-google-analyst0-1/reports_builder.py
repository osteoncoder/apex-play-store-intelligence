#!/usr/bin/env python3
"""Build APEX report payloads from the active catalog — measured values only."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
ART = ROOT / "ml" / "artifacts"

KPI_KEYS = {
    "n_apps": "Total applications",
    "avg_rating": "Average rating",
    "sum_installs": "Sum of reported install floors",
    "sum_reviews": "Total reviews",
    "n_free": "Free apps",
    "n_paid": "Paid apps",
    "n_categories": "Categories",
}

CHART_KEYS = {
    "category_counts": "Category distribution",
    "rating_hist": "Rating distribution",
    "type_mix": "Free vs paid",
    "top_rated": "Top-rated applications",
    "top_installed": "Most installed applications",
}

LIMITATIONS = [
    "Install totals are sums of Play-reported band lower bounds, not unique users or exact downloads.",
    "Listed price is a price tag, not observed revenue.",
    "This catalog is a static snapshot. Reports are not live Play Store monitoring.",
    "ML metrics describe models trained on the APEX default training split, not on a user upload.",
]


def _num(v, digits=None):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    if digits is not None:
        n = round(n, digits)
    return n


def catalog_kpis(df: pd.DataFrame) -> dict:
    rated = df["rating"].dropna() if "rating" in df.columns else pd.Series(dtype=float)
    inst = df["installs"].dropna() if "installs" in df.columns else pd.Series(dtype=float)
    rev = df["reviews"].fillna(0) if "reviews" in df.columns else pd.Series(dtype=float)
    types = df["type"] if "type" in df.columns else pd.Series(dtype=str)
    return {
        "n_apps": int(len(df)),
        "n_categories": int(df["category"].nunique()) if "category" in df.columns else 0,
        "avg_rating": _num(rated.mean(), 3) if len(rated) else None,
        "n_rated": int(len(rated)),
        "sum_installs": int(inst.sum()) if len(inst) else 0,
        "sum_reviews": int(rev.sum()) if len(rev) else 0,
        "n_free": int((types == "Free").sum()),
        "n_paid": int((types == "Paid").sum()),
    }


def _filter_df(df: pd.DataFrame, categories: list[str] | None) -> pd.DataFrame:
    if not categories:
        return df
    want = {c.casefold() for c in categories}
    return df[df["category"].astype(str).str.casefold().isin(want)]


def _top(df: pd.DataFrame, col: str, n=8) -> list[dict]:
    if col not in df.columns:
        return []
    sub = df[df[col].notna()].sort_values(col, ascending=False).head(n)
    out = []
    for _, r in sub.iterrows():
        out.append({
            "app": r.get("app"),
            "app_id": str(r.get("app_id")) if r.get("app_id") is not None else None,
            "category": r.get("category"),
            "rating": _num(r.get("rating"), 2),
            "installs": None if pd.isna(r.get("installs")) else int(r.get("installs")),
            "reviews": None if pd.isna(r.get("reviews")) else int(r.get("reviews")),
        })
    return out


def _charts(df: pd.DataFrame, wanted: list[str] | None) -> dict:
    wanted = wanted or list(CHART_KEYS)
    charts = {}
    if "category_counts" in wanted and "category" in df.columns:
        vc = df["category"].value_counts().head(12)
        charts["category_counts"] = [{"label": str(i), "value": int(v)} for i, v in vc.items()]
    if "rating_hist" in wanted and "rating" in df.columns:
        rated = df["rating"].dropna()
        bins = [i / 4 for i in range(4, 21)]
        counts = pd.cut(rated, bins=bins, include_lowest=True).value_counts().sort_index()
        charts["rating_hist"] = [{"label": str(i), "value": int(v)} for i, v in counts.items()]
    if "type_mix" in wanted and "type" in df.columns:
        vc = df["type"].value_counts()
        charts["type_mix"] = [{"label": str(i), "value": int(v)} for i, v in vc.items()]
    if "top_rated" in wanted:
        charts["top_rated"] = _top(df[df["reviews"] >= 50] if "reviews" in df.columns else df, "rating")
    if "top_installed" in wanted:
        charts["top_installed"] = _top(df, "installs")
    return charts


def _findings(kpis: dict, df: pd.DataFrame) -> list[str]:
    lines = []
    if kpis.get("avg_rating") is not None:
        lines.append(
            f"Mean rating among {kpis['n_rated']:,} rated apps is {kpis['avg_rating']:.2f} / 5."
        )
    if kpis.get("n_apps"):
        share = 100.0 * kpis["n_free"] / kpis["n_apps"] if kpis["n_apps"] else 0
        lines.append(f"{kpis['n_free']:,} of {kpis['n_apps']:,} apps are Free ({share:.1f}%).")
    if "category" in df.columns and len(df):
        top = df["category"].value_counts().index[0]
        n = int(df["category"].value_counts().iloc[0])
        lines.append(f"Largest category in this slice is {top} ({n:,} apps).")
    lines.append("Install sums use reported band floors and overstate unique users if summed.")
    return lines


def build_report(cat, spec: dict, *, metrics=None, anomalies=None, apps=None) -> dict:
    rtype = spec.get("report_type") or "overall"
    title = (spec.get("title") or "").strip() or _default_title(rtype)
    description = (spec.get("description") or "").strip() or None
    categories = spec.get("categories") or []
    kpis_sel = spec.get("kpis") or list(KPI_KEYS)
    charts_sel = spec.get("charts") or list(CHART_KEYS)
    generated = spec.get("generated_on") or datetime.now(timezone.utc).date().isoformat()
    df = cat.df
    notes = list(LIMITATIONS)
    tables = {}
    extra = {}

    if rtype == "category":
        df = _filter_df(df, categories)
        if df.empty:
            raise ValueError("No rows match the selected categor(y/ies) in the active catalog.")
    elif rtype == "app":
        app_id = spec.get("app_id")
        if not app_id:
            raise ValueError("Individual app reports require app_id.")
        hit = cat.get(app_id)
        if not hit:
            raise ValueError("App not found in the active catalog.")
        extra["app"] = hit.get("app")
        df = cat.df[cat.df["app_id"] == app_id]
    elif rtype == "comparison":
        ids = spec.get("app_ids") or []
        if len(ids) < 2:
            raise ValueError("Comparison reports require at least two app_ids.")
        extra["comparison"] = cat.compare(ids)
        df = cat.df[cat.df["app_id"].isin(ids)]
    elif rtype == "ml_performance":
        extra["metrics"] = metrics
        notes.append("This section reprints stored evaluation artifacts; models are not retrained for the report.")
    elif rtype == "anomalies":
        extra["anomalies"] = anomalies
        notes.append("Anomaly flags are statistical/unsupervised, not a fraud or malware verdict.")

    kpis = catalog_kpis(df)
    kpis_out = {k: kpis[k] for k in kpis_sel if k in kpis}
    charts = {} if rtype in ("ml_performance",) else _charts(df, charts_sel)

    if rtype == "overall" or rtype == "category":
        from intel import category_rows
        tables["categories"] = category_rows(df)[:20]

    payload = {
        "title": title,
        "description": description,
        "report_type": rtype,
        "generated_on": generated,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "brand": "APEX — Play Store Intelligence",
        "filters": {
            "categories": categories,
            "kpis": list(kpis_out),
            "charts": list(charts),
            "app_id": spec.get("app_id"),
            "app_ids": spec.get("app_ids") or [],
        },
        "dataset": {
            "source": cat.source,
            "is_sample": cat.is_sample,
            "dataset_key": getattr(cat, "dataset_key", "apex"),
            "n_catalog": int(len(cat.df)),
            "n_slice": int(len(df)),
        },
        "kpis": kpis_out,
        "kpi_labels": {k: KPI_KEYS.get(k, k) for k in kpis_out},
        "charts": charts,
        "tables": tables,
        "findings": _findings(kpis, df),
        "limitations": notes,
        "extra": extra,
    }
    return payload


def _default_title(rtype: str) -> str:
    return {
        "overall": "Play Store analytics overview",
        "category": "Category report",
        "app": "Application report",
        "comparison": "Application comparison report",
        "ml_performance": "ML model performance report",
        "anomalies": "Anomaly detection report",
    }.get(rtype, "APEX report")


def to_csv_bytes(payload: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["APEX report", payload["title"]])
    w.writerow(["generated_on", payload["generated_on"]])
    w.writerow(["source", payload["dataset"]["source"]])
    w.writerow([])
    w.writerow(["kpi", "value"])
    for k, v in payload["kpis"].items():
        w.writerow([payload["kpi_labels"].get(k, k), v])
    cats = payload.get("tables", {}).get("categories") or []
    if cats:
        w.writerow([])
        keys = list(cats[0].keys())
        w.writerow(keys)
        for row in cats:
            w.writerow([row.get(k) for k in keys])
    return buf.getvalue().encode("utf-8")


def to_xlsx_bytes(payload: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    head = Font(bold=True, color="F3F0FF")
    fill = PatternFill("solid", fgColor="3B0764")
    ws["A1"] = "APEX"
    ws["B1"] = payload["title"]
    ws["A1"].font = head
    ws["A1"].fill = fill
    ws["A2"] = "Generated"
    ws["B2"] = payload["generated_on"]
    ws["A3"] = "Source"
    ws["B3"] = payload["dataset"]["source"]
    ws["A5"] = "KPI"
    ws["B5"] = "Value"
    r = 6
    for k, v in payload["kpis"].items():
        ws[f"A{r}"] = payload["kpi_labels"].get(k, k)
        ws[f"B{r}"] = v
        r += 1
    cats = payload.get("tables", {}).get("categories") or []
    if cats:
        ws2 = wb.create_sheet("Categories")
        keys = list(cats[0].keys())
        ws2.append(keys)
        for row in cats:
            ws2.append([row.get(k) for k in keys])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def to_pdf_bytes(payload: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm)
    styles = getSampleStyleSheet()
    brand = ParagraphStyle("brand", parent=styles["Heading1"], textColor=colors.HexColor("#7c3aed"), fontSize=16)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], textColor=colors.HexColor("#0f172a"), fontSize=12)
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=9, leading=12)
    story = [
        Paragraph("APEX — Play Store Intelligence", brand),
        Paragraph(payload["title"], styles["Title"]),
        Paragraph(f"Generated {payload['generated_on']}", body),
        Spacer(1, 8),
    ]
    if payload.get("description"):
        story.append(Paragraph(payload["description"], body))
        story.append(Spacer(1, 6))
    story.append(Paragraph("Selected filters", h2))
    filt = payload["filters"]
    story.append(Paragraph(
        f"Type: {payload['report_type']}. Categories: {', '.join(filt.get('categories') or ['(all)'])}. "
        f"Dataset: {payload['dataset']['source']} ({payload['dataset']['n_slice']:,} of "
        f"{payload['dataset']['n_catalog']:,} rows).",
        body,
    ))
    story.append(Spacer(1, 8))
    story.append(Paragraph("KPI summaries", h2))
    kpi_rows = [["Metric", "Value"]]
    for k, v in payload["kpis"].items():
        kpi_rows.append([payload["kpi_labels"].get(k, k), str(v)])
    t = Table(kpi_rows, colWidths=[90 * mm, 70 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#3b0764")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c4b5fd")),
        ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor("#f5f3ff")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t)
    story.append(Spacer(1, 10))
    for key, rows in payload.get("charts", {}).items():
        if not rows or not isinstance(rows, list) or not isinstance(rows[0], dict):
            continue
        if "label" not in rows[0] or "value" not in rows[0]:
            continue
        story.append(Paragraph(CHART_KEYS.get(key, key), h2))
        data = [["Label", "Value"]] + [[str(x.get("label")), str(x.get("value"))] for x in rows[:15]]
        ct = Table(data, colWidths=[110 * mm, 50 * mm])
        ct.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0ea5e9")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#bae6fd")),
        ]))
        story.append(ct)
        story.append(Spacer(1, 8))
    story.append(Paragraph("Analytical findings", h2))
    for line in payload.get("findings") or []:
        story.append(Paragraph("• " + line, body))
    story.append(Spacer(1, 8))
    story.append(Paragraph("Data source and limitations", h2))
    story.append(Paragraph(
        f"Source file: {payload['dataset']['source']}. Sample flag: {payload['dataset']['is_sample']}.",
        body,
    ))
    for line in payload.get("limitations") or []:
        story.append(Paragraph("• " + line, body))
    extra = payload.get("extra") or {}
    if extra.get("metrics"):
        story.append(Paragraph("Stored model metrics (excerpt)", h2))
        story.append(Paragraph(json.dumps(extra["metrics"], default=str)[:2500], body))
    if extra.get("anomalies"):
        story.append(Paragraph("Anomaly summary", h2))
        an = extra["anomalies"]
        story.append(Paragraph(
            f"Analyzed {an.get('total_analyzed')} rows; flagged {an.get('n_flagged')}. "
            f"A flag is not a fraud verdict.",
            body,
        ))
    doc.build(story)
    return buf.getvalue()
