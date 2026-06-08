# SACS-Amazonia synthetic MVP

Projeto operacional inicial do SACS-Amazonia, com painel em Shiny for Python, dados sinteticos e simulacao local da arquitetura em 5 VMs.

## Objetivo

Este repositorio comeca pelo painel e pelos contratos de dados. Os demais componentes existem como servicos mockados para que a topologia evolua sem reescrever o painel:

- VM1: pipeline Dagster sintetico.
- VM2: estado compartilhado, com Postgres, MinIO e MLflow no Docker Compose.
- VM3: treino dummy com scikit-learn e MLflow.
- VM4: FastAPI de inferencia mockada.
- VM5: Shiny for Python lendo alertas prontos.

## Desenvolvimento sem Docker

```powershell
cd C:\Users\Readone\Desktop\sacs\climasys_synthetic_data
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[all]"
Copy-Item .env.example .env
sacs-seed-synthetic
uvicorn services.inference.main:app --reload --port 8000
shiny run apps/panel/app.py --reload --port 8050
```

Painel: <http://127.0.0.1:8050>
API: <http://127.0.0.1:8000/docs>

## Desenvolvimento com Docker Compose

```powershell
cd C:\Users\Readone\Desktop\sacs\climasys_synthetic_data
docker compose -f infra/compose/docker-compose.yml up --build
```

Servicos principais:

- Painel: <http://localhost:8050>
- API: <http://localhost:8000/docs>
- MLflow: <http://localhost:5000>
- MinIO console: <http://localhost:9001>
- Dagster: <http://localhost:3000>

## Contrato minimo de alerta

O painel consome registros com estes campos:

- `alert_id`, `municipality_code`, `municipality_name`, `uf`
- `valid_from`, `valid_to`, `severity`, `status`
- `temperature_c`, `heat_index_c`, `expected_hospitalizations`, `expected_deaths`
- `model_name`, `model_version`, `created_at`

## Estado atual

Este primeiro corte usa SQLite para o dado funcional do painel/API. O Compose ja sobe Postgres, MinIO e MLflow para simular a VM2, mas a troca SQLite -> Postgres fica para a proxima integracao.

