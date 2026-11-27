# DEMO_GUIDE — APEX

## 1. Introduction

APEX is Play Store Intelligence: cleaned listings, models that do not retrain per click, and a workspace for reports and accounts.

## 2. Problem

Raw Play dumps mix install bands, missing ratings, and shifted cells. APEX shows measured facts and labels estimates as estimates.

## 3. Dashboard (≈45s)

Sign in. Overview KPIs: app count, sum of **install floors**, mean rating of rated apps, review sum. Charts 01–06. Customize / restore layout.

## 4. App Explorer

Search and filter. Open a row. Content rating is joined from the scrape when present, otherwise unavailable.

## 5. Comparison

Add 2–5 apps. Radar is normalized per axis, not a quality score.

## 6. Category and market

48 categories on the default sample. Install sums are floors.

## 7. AI Insights

Generate. Rules, not an LLM. High-install + low-rating is a heuristic.

## 8. Rating prediction

Education, 24 MB, $0, 1200 reviews → model output (clip [1,5]). No install field (leakage). Weak R² shown from stored test metrics.

## 9. Install classification

M2 classes from the pipeline. Probabilities. Reviews excluded.

## 10. Anomalies

Flags ≠ fraud. Isolation Forest + rules. Open a flagged app.

## 11. Watchlist

Save from detail. Server-side when signed in.

## 12. Dataset upload

CSV with App + Category. Clean copy separate. Activate only when ready. Chip shows default vs upload. Models stay APEX-trained.

## 13. Reports

Preview overall → PDF. Limitations footer.

## 14. Conclusion

Snapshot analytics with honest metrics. Not a live store.

---

### Five-minute script

0:00 problem / snapshot. 0:40 Overview KPIs. 1:20 Explorer + detail. 2:00 Category. 2:30 Insights generate. 3:10 Rating predictor + R². 3:40 Classifier probabilities. 4:10 Anomaly disclaimer. 4:30 Report preview. 4:50 limitations (bands, sample, no live feed).

### Likely questions

**Why is R² ~0.05?** Size, price, category, and log reviews explain little of rating variance. The dashboard does not hide that.

**Why is M2 accuracy below dummy?** Majority class is huge (Under 10K). Selection used validation **macro-F1**.

**Are installs exact?** No. Band floors.

**SHAP?** Not a dependency. Ablation + impurity importance.

**Live alerts?** No. Evaluate on the loaded frame.

**Postgres?** Schema is upgradeable; runtime is SQLite.
