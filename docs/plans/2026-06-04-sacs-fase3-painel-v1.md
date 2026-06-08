---
title: "Fase 3 — Painel v1 (mapa + plotly + avaliação + tema)"
executor: "Codex"
status: "proposto"
---

# Fase 3 — Painel v1

**Objetivo:** painel com 5 abas, mapa coroplético do Brasil (centrado na Amazônia, sem recorte de dados) colorido por severidade, gráficos plotly,
aba de avaliação e tema "Forest Canopy". Roda em Tier 0 (`shiny run`) e no compose. **Depende** do módulo
`sacs_core.geo` (plano do mapa) e da Fase 2.

## O que implementar

1. **`pyproject.toml`** — extra `panel` ganha `plotly>=5.22` e `shinywidgets>=0.3`.
2. **`apps/panel/app.py`** — 5 `nav_panel`:
   - **Resumo:** KPIs (total, municípios, maior nível) + card do último alerta.
   - **Mapa:** ver o plano do mapa ([2026-06-04-sacs-map-converter-module.md](2026-06-04-sacs-map-converter-module.md)) — estados como base + municípios como pontos + atualização só-cor + tela cheia. (Esse plano é dono da aba Mapa.)
   - **Municípios:** tabela filtrável por UF e severidade.
   - **Série temporal:** linha plotly (internações/óbitos esperados por data).
   - **Avaliação:** evento observado = dia com `excess_mort_pct > 10`; alerta = severidade ≥ `yellow`;
     `hhws.evaluate_hhws` → sensibilidade/especificidade/PPV/PSS vs alvos OMS (0.80 / 0.70 / 0.65 / 0.30) + matriz de contingência.
3. **`apps/panel/www/forest_canopy.css`** — paleta do R (`primary #10B981`, etc.) aplicada no `page_navbar`.
   Cores de severidade vêm de `geo.SEVERITY_HEX` (fonte única) no mapa, KPIs e tabelas.

Dados vêm de `db.list_alerts` / `db.latest_alert` (já existe) + `geo.load_states`/`load_municipalities`.
O painel **só lê** — não recalcula HHWS.

**Pronto quando:** `shiny run apps/panel/app.py` mostra as 5 abas com o mapa colorido por severidade;
`docker compose -f infra/compose/docker-compose.yml up` serve o painel em `/painel`. (Testes depois.)
