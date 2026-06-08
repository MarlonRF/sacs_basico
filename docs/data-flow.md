# Data flow

The MVP starts with synthetic data and keeps the same shape expected from the real system.

1. The synthetic generator creates municipal daily alerts.
2. SQLite stores the alert contract consumed by API and panel.
3. The FastAPI service can create a new mock inference through `/predict`.
4. The Shiny panel reads the latest alerts and renders the operational view.
5. The optional training job reads the same alerts and logs a dummy model to MLflow.

In later phases, synthetic records are replaced by Dagster assets that consume ClimaSUS libraries and real data sources.

