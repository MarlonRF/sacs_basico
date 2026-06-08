# Architecture

This project implements the first executable scaffold for the SACS-Amazonia MVP.

## Local services

- `apps/panel`: Shiny for Python panel. Reads ready alerts from the shared contract.
- `services/inference`: FastAPI mock inference service. Creates alert records from synthetic weather input.
- `services/training`: dummy training job. Fits a linear model and logs to MLflow when available.
- `orchestration/sacs_pipeline`: Dagster asset that seeds synthetic alerts.
- `src/sacs_core`: shared settings, schemas, SQLite persistence, and synthetic data generator.

## VM simulation

The Docker Compose topology maps the architecture document to services:

- VM1: `dagster`
- VM2: `postgres`, `minio`, `mlflow`
- VM3: `training`
- VM4: `inference`
- VM5: `caddy` + `panel`

SQLite is still the functional alert store in this cut. Postgres is already present to support MLflow and to prepare the next integration step.

