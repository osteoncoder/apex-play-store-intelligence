# System architecture

APEX is a monolith: FastAPI serves static files and JSON APIs from one process.

```mermaid
flowchart LR
  Browser["Browser UI\nHTML/CSS/JS + Plotly"]
  API["FastAPI app.py"]
  Cat["In-memory Catalog"]
  ML["joblib pipelines M1/M2"]
  IF["Isolation Forest index"]
  DB["SQLite workspace.db"]
  Disk["data/uploads"]

  Browser -->|same-origin fetch + cookie| API
  API --> Cat
  API --> ML
  API --> IF
  API --> DB
  API --> Disk
  Cat -->|apps.json once at startup| API
```

```mermaid
flowchart TD
  Raw["CSV scrape or sample"] --> Clean["clean.py"]
  Clean --> JSON["data/apps.json"]
  JSON --> Load["catalog.load()"]
  Load --> Views["Explorer / Category / Market / Insights"]
  Load --> IF2["anomaly_index.build"]
  Train["train_models.py"] --> Art["ml/artifacts"]
  Art --> Pred["/api/predict/*"]
```

```mermaid
sequenceDiagram
  participant U as User
  participant UI as Browser
  participant API as FastAPI
  participant P as Saved pipeline
  U->>UI: Submit category, size, price, reviews
  UI->>API: POST /api/predict/rating
  API->>API: clean_category + clip [1,5]
  API->>P: predict (no fit)
  P-->>API: scalar
  API-->>UI: predicted_rating, assumptions, ablation
```

```mermaid
erDiagram
  USERS ||--o{ SESSIONS : has
  USERS ||--o{ WATCHLIST : saves
  USERS ||--o{ PREDICTIONS : stores
  USERS ||--o{ DATASETS : uploads
  USERS ||--o{ ALERTS : defines
  USERS ||--o{ NOTIFICATIONS : receives
  USERS ||--o| DASHBOARD_PREFS : layout
  USERS ||--o{ SAVED_REPORTS : specs
```
