# Planos do SACS-Amazônia

Planos de implementação no formato da governança ClimaSUS (autossuficientes — a IA implementadora
recebe prompt mínimo + o caminho do plano). **Claude Code** propõe e revisa; **outra IA** implementa.

## Roadmap até a v1 funcional

| # | Plano | Status | Depende de |
|---|---|---|---|
| Fase 1 | Porte do `hhws_core.R` → `sacs_core/hhws.py` (5 funções puras) | **concluído** (15 testes) | — |
| Mapas | [Municípios como polígonos (choropleth) do `data/municipios.parquet`](2026-06-04-sacs-map-converter-module.md) | **proposto** | `data/municipios.parquet` (mapconv) |
| Fase 2 | [HHWS real no dado (synthetic + inferência)](2026-06-04-sacs-fase2-hhws-no-dado.md) | **proposto** | Fase 1 |
| Fase 3 | [Painel v1 (mapa + plotly + avaliação + tema)](2026-06-04-sacs-fase3-painel-v1.md) | **proposto** | Mapas + Fase 2 |

> **Mapas** e **Fase 2** são independentes (podem ir em paralelo). **Fase 3** consome os dois.

## Definição de "v1 funciona" (Definition of Done)

A primeira versão está pronta quando, **com dados sintéticos**, o laço completo roda nos dois modos:

- [ ] `pip install -e ".[all]"` + `sacs-seed-synthetic` popula o SQLite com alertas **classificados pelo HHWS real** (Fase 2), contendo os 5 níveis.
- [ ] `sacs-build-geo` (com `SACS_GEO_SOURCE_DIR` apontando para `map_shape_convert/out`) gera os assets GeoJSON da Amazônia Legal (Mapas), versionados no repo.
- [ ] `shiny run apps/panel/app.py` (Tier 0, sem Docker) abre o painel com 5 abas, **mapa coroplético colorido** + série plotly + avaliação (Fase 3).
- [ ] `docker compose -f infra/compose/docker-compose.yml up` (Tier 1) sobe painel + inferência + (postgres/minio/mlflow); painel acessível via Caddy em `/painel`, API em `/api`.
- [ ] `/api/predict` devolve alerta com severidade derivada do `hhws`.
- [ ] `pytest tests/` e `ruff check` verdes.

## Fora da v1 (pós-v1, planos futuros)

- Troca SQLite → Postgres como store de aplicação.
- Cliente **MONAN** real (hoje mock) + ingestão CPTEC.
- Treino real (sklearn/DLNM) integrado ao MLflow e à inferência.
- Reaproveitar `climasus-etl-dagster` para a ingestão DATASUS (VM1).
- Autenticação/TLS na borda (Caddy), human-in-the-loop operacional, deploy nas 5 VMs.
- **Mapa fase 2:** vector tiles (`.pmtiles`) + maplibre/WebGL — choropleth municipal completo do Brasil, escala com zoom (custo ∝ janela). Hoje a v1 usa estados + pontos.
