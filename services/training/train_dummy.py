"""Train a small deterministic model and optionally log it to MLflow."""

from __future__ import annotations

import pandas as pd

from sacs_core.config import PROJECT_ROOT, get_settings
from sacs_core.db import list_alerts
from sacs_core.synthetic import seed_database


def main() -> None:
    settings = get_settings()
    if not list_alerts(limit=1, settings=settings):
        seed_database(settings)

    alerts = list_alerts(limit=10_000, settings=settings)
    df = pd.DataFrame([alert.model_dump(mode="json") for alert in alerts])
    model_dir = PROJECT_ROOT / "artifacts" / "models"
    model_dir.mkdir(parents=True, exist_ok=True)

    try:
        import joblib
        import mlflow
        from sklearn.linear_model import LinearRegression
        from sklearn.metrics import mean_absolute_error
        from sklearn.model_selection import train_test_split
    except ImportError as exc:
        raise RuntimeError(
            "Training requires the 'training' extra: pip install -e '.[training]'"
        ) from exc

    X = df[["temperature_c", "heat_index_c"]].astype(float)
    y = df["expected_hospitalizations"].astype(float)
    X_train, X_test, y_train, y_test = train_test_split(X, y, random_state=42, test_size=0.25)

    model = LinearRegression()
    model.fit(X_train, y_train)
    pred = model.predict(X_test)
    mae = float(mean_absolute_error(y_test, pred))

    model_path = model_dir / "synthetic_linear_hospitalizations.joblib"
    joblib.dump(model, model_path)

    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    mlflow.set_experiment("sacs-synthetic")
    with mlflow.start_run(run_name="synthetic-linear-baseline"):
        mlflow.log_param("features", ["temperature_c", "heat_index_c"])
        mlflow.log_metric("mae", mae)
        mlflow.log_artifact(str(model_path))

    print(f"Saved model to {model_path}")
    print(f"Logged MLflow run with mae={mae:.4f}")


if __name__ == "__main__":
    main()

