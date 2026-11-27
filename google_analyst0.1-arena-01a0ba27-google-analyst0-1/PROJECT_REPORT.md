# Project report

APEX turns a documented Play Store scrape into an honest analytics workspace. Cleaning lives in `clean.py`. Charts read `data/apps.json`. M1/M2 are trained offline (`train_models.py`, seed 42, grouped split) and loaded once. Phase 1–4 added routing, insights, explainability, Isolation Forest, reports, accounts, and uploads. Phase 5 adds production config, static-file blocking, tests, and documentation.

**What the data supports:** cross-sectional ratings, review counts, install-band floors, size, list price, category. **What it does not:** live updates, exact installs, revenue, maps, cumulative growth curves.

Default catalog: 40,000 cleaned rows, 48 categories. M1 test R² ≈ 0.05. M2-without-reviews Decision Tree test accuracy ≈ 0.656 / macro-F1 ≈ 0.311 (selected on validation macro-F1, not accuracy).
