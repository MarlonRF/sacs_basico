---
title: "Fase 2 — HHWS real no dado (synthetic + inferência)"
executor: "Codex"
status: "proposto"
---

# Fase 2 — ligar o `hhws.py` ao dado

**Objetivo:** `synthetic.py` e a inferência passam a classificar severidade via `sacs_core.hhws`
(Steadman + P90 + dias consecutivos + `classify_alert_level`), em vez da heurística ad-hoc. Dado continua
sintético e determinístico. `hhws.py` já existe e está testado — **não alterar**.

## O que implementar

1. **`src/sacs_core/schemas.py`** — `PredictionRequest` ganha campos **opcionais** `consecutive_days: int = 1`
   e `excess_mortality_pct: float = 0.0` (não quebrar chamadas existentes).
2. **`src/sacs_core/config.py`** — `Settings.alert_autopublish_max_severity: str = "orange"`.
3. **`src/sacs_core/synthetic.py`** — remover `_severity_for_heat_index` e o índice de calor falso. Por município:
   gerar série determinística de `tmax`/`rh` → `heat_index_steadman` por dia → `heat_threshold(serie_hi, 90)` →
   `consecutive_exceedances(hi > threshold)` até cada dia → `excess_mort_pct` **sintético determinístico**
   (cresce com `consecutive_days` e com `hi - threshold`) → `classify_alert_level(...)` →
   `severity = hhws.SEVERITY_FROM_LEVEL[level]`. Garantir que os **5 níveis** aparecem no seed. `model_name="hhws_rule_v1"`.
4. **`services/inference/main.py`** — `/predict` usa `heat_index_steadman` + `classify_alert_level`
   (`consecutive_days`/`excess_mortality_pct` da request ou defaults); `status` = `pending_review` se a severidade
   for acima de `alert_autopublish_max_severity`, senão `published`. Remover a heurística duplicada.

**Pronto quando:** `grep _severity_for_heat_index` não acha nada; `sacs-seed-synthetic` gera os 5 níveis;
`/predict` devolve severidade vinda do `hhws`. (Testes ficam para depois.)
