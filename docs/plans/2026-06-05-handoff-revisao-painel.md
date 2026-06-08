# Handoff — Revisão do Painel SACS-Amazônia

**Data:** 2026-06-05  
**Gerado por:** Sessão de revisão multi-agente (Backend Engineer + Test Engineer + Software Architect) + implementação parcial pelo GitHub Copilot.  
**Destinatário:** IA implementadora (Codex ou equivalente).  
**Projeto:** `painel_synth/` dentro do workspace `sacs/`

---

## 1. Contexto do Projeto

O **SACS-Amazônia** é um sistema de alertas de calor para saúde pública na região amazônica. Este subprojeto (`painel_synth/`) é o MVP sintético: todos os dados são gerados deterministicamente — sem DATASUS nem INMET reais ainda.

### Stack

- **Painel:** Shiny for Python + Plotly (`go.Choroplethmap`) + ShinyWidgets
- **Core:** `sacs_core` (Pydantic, SQLite, HHWS puro em stdlib, geometrias via PyArrow/Shapely)
- **Algoritmo:** Heat-Health Warning System portado de R (NWS Rothfusz completo)
- **Dados:** SQLite local, geometrias em `data/municipios.parquet` (GeoParquet com WKB)
- **Serviços:** FastAPI (`services/inference/`) + Dagster (`orchestration/`)

### Estrutura relevante

```
painel_synth/
├── apps/panel/
│   ├── app.py                  ← app Shiny (MODIFICADO)
│   └── www/forest_canopy.css   ← tema CSS (MODIFICADO)
├── src/sacs_core/
│   ├── severity.py             ← NOVO (fonte única de SEVERITY_ORDER/RANK/LABELS)
│   ├── db.py                   ← MODIFICADO (WAL + _initialized_paths guard)
│   ├── hhws.py                 ← inalterado
│   ├── schemas.py              ← inalterado
│   ├── synthetic.py            ← inalterado
│   ├── config.py               ← inalterado
│   └── geo/
│       ├── __init__.py         ← MODIFICADO (re-exporta severity constants)
│       ├── choropleth.py       ← MODIFICADO (importa de severity.py)
│       └── loader.py           ← NÃO MODIFICADO (tarefa pendente S1.2)
├── tests/
│   ├── test_db.py              ← NOVO
│   ├── test_choropleth.py      ← NOVO
│   ├── test_panel.py           ← EXPANDIDO
│   ├── test_hhws.py            ← EXPANDIDO
│   └── test_schemas.py         ← EXPANDIDO
└── docs/plans/
    └── 2026-06-05-sacs-painel-revisao-correcoes.md  ← plano formal
```

---

## 2. Relatórios dos Agentes

### 2.1 Backend Engineer — Problemas encontrados

#### 🔴 Críticos

**C1 — SQLite sem WAL mode** (`db.py`)  
`connect()` usava journal `DELETE`. Com `invalidate_later(30)` e múltiplas sessions Shiny, leituras concorrentes durante escrita disparavam `OperationalError: database is locked`.  
**→ CORRIGIDO:** `PRAGMA journal_mode=WAL` + `PRAGMA synchronous=NORMAL` + `timeout=10`.

**C2 — `_highest_severity` lançava `KeyError`** (`app.py`)  
`max(values, key=lambda v: SEVERITY_ORDER[str(v)])` crasheava para severity inválida/nula.  
**→ CORRIGIDO:** filtra apenas valores presentes em `SEVERITY_ORDER` antes do `max`.

**C3 — `SEVERITY_ORDER` duplicado** (`app.py` e `choropleth.py`)  
Definido duas vezes, com `SEVERITY_RANK` (0–4 vs 1–5) coexistindo sem separação clara.  
**→ CORRIGIDO:** criado `sacs_core/severity.py` como fonte única; ambos os módulos importam dele.

**C4 — Métricas HHWS circulares** (`app.py`)  
`predicted` e `observed` derivam ambos de `excess_mort_pct`. Sensibilidade/PPV/PSS medem consistência interna do gerador, não capacidade preditiva real.  
**→ CORRIGIDO:** banner visual obrigatório "DADOS SINTÉTICOS" na aba Avaliação.

#### 🟡 Importantes

**I1 — `invalidate_later(30)` recalculava o mapa inteiro** — parcialmente mitigado pela separação de `hhws_metrics()` como `reactive.calc`.

**I2 — `_latest_alerts` descarta 97% dos dados silenciosamente** — comportamento intencional para snapshot atual, mas opaco. **Pendente S1.3** (opcional, baixa prioridade).

**I3 — `init_database()` em toda operação CRUD** — executava DDL a cada query.  
**→ CORRIGIDO:** `_initialized_paths: set[Path]` guard — DDL executado uma única vez por path por processo.

**I4 — `latest_alert_card` fora da reactive chain** — inconsistência temporal.  
**→ CORRIGIDO:** usa `alert_records()[0]` em vez de `latest_alert()` direto.

**I5 — Truncamento silencioso na tabela** (150 registros sem aviso).  
**→ CORRIGIDO:** exibe "Exibindo N de T registros. Use os filtros para refinar."

**I6 — `evaluation_metrics` e `confusion_matrix` calculavam `evaluate_hhws` separadamente.**  
**→ CORRIGIDO:** extraído como `reactive.calc hhws_metrics()`.

**I7 — Bug no colorscale `extreme`** (intervalo de largura zero, `start=end=1.0`).  
**→ CORRIGIDO:** `n = len(colors)` = 6, cada cor ocupa `1/6` do intervalo; `zmax=6`.

**I8 — `seed_database()` na reactive chain** — race condition TOCTOU.  
**→ CORRIGIDO:** `_bootstrap_db_once()` executado no nível de módulo (startup único).

#### 🔵 Melhorias / Não implementadas

- `alert_id` baseado em string sem UUID (adequado para MVP sintético; mover para Fase 2)
- `lru_cache` por processo (problema só com múltiplos workers; fora do Tier 0)
- `INSERT OR REPLACE` — verificado: já era `ON CONFLICT DO UPDATE` (falso positivo do agente)

---

### 2.2 Test Engineer — Gaps identificados

#### Gaps críticos

| Gap | Módulo | Status |
|-----|--------|--------|
| `_highest_severity` com severity inválida → `KeyError` | `app.py` | **Teste adicionado** + bug corrigido |
| `evaluate_hhws` com `observed` todo `False` → `pss=NaN` | `hhws.py` | **Teste adicionado** |
| `heat_index_steadman` correções low/high-RH nunca exercitadas | `hhws.py` | **Testes adicionados** |
| `_latest_alerts` com timestamps idênticos | `choropleth.py` | **Teste adicionado** |
| `db.py` — zero testes diretos | `db.py` | **`test_db.py` criado** |
| `geo/choropleth.py` — zero testes | `choropleth.py` | **`test_choropleth.py` criado** |

#### Cobertura estimada (após expansão)

| Módulo | Antes | Depois |
|--------|-------|--------|
| `hhws.py` | Média | Alta |
| `schemas.py` | Baixa | Alta |
| `db.py` | Ausente | Alta |
| `geo/choropleth.py` | Ausente | Média–Alta |
| `app.py` (funções puras) | Ausente | Média |
| `geo/loader.py` | Ausente | Ausente (pendente) |
| `config.py` | Ausente | Ausente (pendente) |

---

### 2.3 Software Architect — Riscos arquiteturais

#### Críticos (impedem produção)

| Risco | Status |
|-------|--------|
| `SEVERITY_ORDER` duplicado com semânticas divergentes | **CORRIGIDO** |
| SQLite sem WAL com múltiplas sessions | **CORRIGIDO** |
| `seed_database()` chamado pela UI (race condition) | **CORRIGIDO** |
| `init_database()` em toda operação CRUD | **CORRIGIDO** |

#### Importantes (dívida para Fase 2)

| Risco | Status |
|-------|--------|
| Schema GeoParquet com dualidade `CD_MUN`/`cod_ibge` | **PENDENTE S1.2** |
| `_latest_alerts` descarta 97% dos dados silenciosamente | Pendente S1.3 (opcional) |
| `lru_cache` por processo — ineficaz com múltiplos workers | Fora de escopo Tier 0 |
| `alert_id` sem UUID — colisão multi-modelo em produção | Fase 2 |
| SQLite → PostgreSQL | "Fora da v1" conforme README |

#### Arquitetura alvo (resumo)

```
Atual:  UI → seed_database() fallback → SQLite (sem WAL) → lru_cache por processo
Alvo:   Dagster (ingest DATASUS/INMET) → PostgreSQL → Redis (polígonos) → UI (sem seed)
```

---

## 3. Estado Atual dos Arquivos Modificados

### `src/sacs_core/severity.py` (NOVO)

```python
"""Single source of truth for alert severity ordering and labels."""
from __future__ import annotations

SEVERITY_ORDER: dict[str, int] = {
    "green": 0, "yellow": 1, "orange": 2, "red": 3, "extreme": 4,
}
SEVERITY_RANK: dict[str, int] = {
    "green": 1, "yellow": 2, "orange": 3, "red": 4, "extreme": 5,
}
SEVERITY_LABELS: dict[str, str] = {
    "green": "Normal", "yellow": "Atencao", "orange": "Aviso",
    "red": "Emergencia", "extreme": "Extrema",
}
```

### `src/sacs_core/db.py` — mudanças aplicadas

```python
# connect(): adicionado WAL mode
conn = sqlite3.connect(path, timeout=10)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA synchronous=NORMAL")

# init_database(): guard _initialized_paths
_initialized_paths: set[Path] = set()

def _ensure_initialized(settings: Settings) -> None:
    if settings.sqlite_path not in _initialized_paths:
        _do_init(settings)
        _initialized_paths.add(settings.sqlite_path)

def init_database(settings=None) -> Path:
    settings = settings or get_settings()
    _ensure_initialized(settings)
    return settings.sqlite_path

# list_alerts, latest_alert, upsert_alerts: chamam _ensure_initialized em vez de init_database
```

### `src/sacs_core/geo/choropleth.py` — mudança aplicada

```python
# Removidas definições locais de SEVERITY_ORDER e SEVERITY_RANK
# Adicionado:
from sacs_core.severity import SEVERITY_ORDER, SEVERITY_RANK
```

### `src/sacs_core/geo/__init__.py` — mudança aplicada

```python
# Adicionado re-export:
from sacs_core.severity import SEVERITY_LABELS, SEVERITY_ORDER, SEVERITY_RANK
# Adicionados a __all__: "SEVERITY_ORDER", "SEVERITY_RANK", "SEVERITY_LABELS"
```

### `apps/panel/app.py` — mudanças aplicadas

```python
# 1. Importa de severity.py em vez de definir localmente
from sacs_core.severity import SEVERITY_LABELS, SEVERITY_ORDER

# 2. Bootstrap idempotente no nível de módulo
def _bootstrap_db_once() -> None:
    if not list_alerts(limit=1):
        seed_database()
_bootstrap_db_once()

# 3. _alert_records simplificado (sem fallback de seed)
def _alert_records(limit=10_000) -> list[AlertRecord]:
    return list_alerts(limit=limit)

# 4. _highest_severity seguro contra KeyError
def _highest_severity(values: pd.Series) -> str:
    valid = [str(v) for v in values if str(v) in SEVERITY_ORDER]
    if not valid:
        return "-"
    return max(valid, key=lambda v: SEVERITY_ORDER[v])

# 5. _severity_colorscale corrigido (zmax=6, 6 intervalos iguais)
n = len(colors)  # 6
for rank, color in enumerate(colors):
    scale.append([rank / n, color])
    scale.append([(rank + 1) / n, color])
# E no trace: zmax=6

# 6. _html_table com aviso de truncamento
total = len(df)
shown = min(_TABLE_LIMIT, total)
if total > _TABLE_LIMIT:
    return ui.tags.div(table, ui.tags.p(f"Exibindo {shown} de {total} registros...",
                                         class_="truncation-notice"))

# 7. latest_alert_card usa reactive chain
def latest_alert_card():
    records = alert_records()  # era: latest_alert() direto
    if not records: ...
    alert = records[0]

# 8. hhws_metrics() como reactive.calc (elimina cálculo duplicado)
@reactive.calc
def hhws_metrics() -> dict | None:
    df = alerts_df()
    if df.empty: return None
    predicted = (df["severity_rank"] >= SEVERITY_ORDER["yellow"]).tolist()
    observed = (df["excess_mort_pct"] > 10).tolist()
    return hhws.evaluate_hhws(predicted, observed)

# 9. Banner "DADOS SINTÉTICOS" na aba Avaliação
banner = ui.tags.div(
    ui.tags.strong("Dados sinteticos — metricas para validacao interna"),
    ui.tags.p("As metricas abaixo medem consistencia interna do gerador sintetico, "
              "nao a capacidade preditiva do sistema. "
              "Nao utilizar para tomada de decisao clinica ou de saude publica.",
              class_="banner-text"),
    class_="synthetic-warning-banner",
)
```

### `apps/panel/www/forest_canopy.css` — classes adicionadas

```css
.synthetic-warning-banner {
  background: #FFFBEB;
  border-left: 4px solid #F59E0B;
  border-radius: 6px;
  margin-bottom: 16px;
  padding: 12px 16px;
}
.synthetic-warning-banner strong { color: #92400E; display: block; font-size: 0.9rem; margin-bottom: 4px; }
.banner-text { color: #78350F; font-size: 0.82rem; margin: 0; }
.truncation-notice { color: var(--forest-muted); font-size: 0.82rem; font-style: italic; margin-top: 8px; }
```

---

## 4. Novos Arquivos de Teste

### `tests/test_db.py` (NOVO)

Cobre: banco vazio retorna `[]`/`None`, round-trip upsert→list, semântica de upsert (mesmo `alert_id` atualiza), `latest_alert` retorna o mais recente, `limit` respeitado, `_initialized_paths` idempotente.

### `tests/test_choropleth.py` (NOVO)

Cobre: `_latest_alerts` com lista vazia, elemento único, dois timestamps diferentes, timestamps idênticos (ambos retornados), múltiplos dias (só o mais recente); `severity_ranks` sem alertas retorna z=0; `choropleth_features` com `level` inválido lança `ValueError`; cor correta para alerta; cor `NO_ALERT_HEX` para municípios sem alerta.

### `tests/test_panel.py` (EXPANDIDO)

Adicionados: `_highest_severity` com série vazia, valor único, máximo correto, todos inválidos (retorna "-"), mistura válido+inválido; `_alerts_frame` com entrada vazia e com dados (colunas derivadas); `_filtered_alerts` com "Todas/Todas", UF inexistente, filtro por UF, filtro por severidade, ordenação descendente.

### `tests/test_hhws.py` (EXPANDIDO)

Adicionados: fronteiras de domínio do `heat_index_steadman` (`-10.0`, `65.0`, `RH=0`, `RH=100`); out-of-range lança `ValueError`; correção low-RH (estação seca amazônica) reduz HI; correção high-RH aumenta HI; `consecutive_exceedances` com elemento único (True/False), alternados; `quantile` com extremos, elemento único, None/NaN, lista vazia, percentil inválido; `evaluate_hhws` com todos `observed=False`, todos predicted True/False, predição perfeita.

### `tests/test_schemas.py` (EXPANDIDO)

Adicionados: códigos de 6/8 dígitos e com letras rejeitados; leading zeros aceito (`"0123456"`); `uf` normalizado para uppercase; UF com 1 ou 3 chars rejeitado; `valid_to == valid_from` e `valid_to < valid_from` rejeitados; campos negativos rejeitados.

---

## 5. Tarefa Pendente — S1.2: Schema GeoParquet Contratado

**Status:** em andamento no momento do handoff. **Não foi implementado ainda.**

### Problema

`geo/loader.py` aceita tanto `CD_MUN` quanto `cod_ibge` (e `SIGLA_UF`/`uf_sigla`) via fallback silencioso:

```python
code_col = _column(names, "CD_MUN", "cod_ibge")   # aceita os dois!
uf_col   = _column(names, "SIGLA_UF", "uf_sigla") # aceita os dois!
```

Se o parquet de produção usar coluna diferente do de desenvolvimento, geometrias somem **sem erro**.

### O que implementar

**Arquivo:** `src/sacs_core/geo/loader.py`

**Lógica:**

```python
import os

# Schema canônico (alinhado ao guia DuckDB existente em painel_synth/guia-geoparquet-duckdb-plotly.md)
_CANONICAL_CODE_COL  = "cod_ibge"
_CANONICAL_NAME_COL  = "nome"
_CANONICAL_UF_COL    = "uf_sigla"
_CANONICAL_STATE_COL = "cod_uf"
_CANONICAL_REGION_COL = "cod_rgint"

# Schema legado (shapefiles IBGE originais)
_LEGACY_CODE_COL   = "CD_MUN"
_LEGACY_NAME_COL   = "NM_MUN"
_LEGACY_UF_COL     = "SIGLA_UF"
_LEGACY_STATE_COL  = "CD_UF"
_LEGACY_REGION_COL = "CD_RGINT"

def _resolve_schema(names: set[str]) -> dict[str, str | None]:
    """
    Retorna o mapeamento de colunas.
    Schema canônico tem prioridade. Schema legado é aceito via SACS_GEO_LEGACY_SCHEMA=1.
    Caso nenhum schema seja detectado, lança ValueError com mensagem clara.
    """
    # Tenta schema canônico primeiro
    if _CANONICAL_CODE_COL in names:
        return {
            "code": _CANONICAL_CODE_COL,
            "name": _CANONICAL_NAME_COL,
            "uf": _CANONICAL_UF_COL,
            "state": _CANONICAL_STATE_COL,
            "region": _CANONICAL_REGION_COL if _CANONICAL_REGION_COL in names else None,
        }
    # Tenta schema legado (opt-in)
    if _LEGACY_CODE_COL in names:
        if not os.environ.get("SACS_GEO_LEGACY_SCHEMA"):
            raise ValueError(
                f"Municipality parquet uses legacy schema (column '{_LEGACY_CODE_COL}' found "
                f"but canonical '{_CANONICAL_CODE_COL}' is missing). "
                "Set SACS_GEO_LEGACY_SCHEMA=1 to allow legacy schema, "
                "or regenerate the parquet with mapconv using the canonical schema."
            )
        return {
            "code": _LEGACY_CODE_COL,
            "name": _LEGACY_NAME_COL,
            "uf": _LEGACY_UF_COL,
            "state": _LEGACY_STATE_COL,
            "region": _LEGACY_REGION_COL if _LEGACY_REGION_COL in names else None,
        }
    raise ValueError(
        f"Municipality parquet missing required code column. "
        f"Expected '{_CANONICAL_CODE_COL}' (canonical) or '{_LEGACY_CODE_COL}' (legacy). "
        f"Columns found: {sorted(names)}"
    )
```

**Aplicar em `_load_municipality_points` e `_load_municipality_polygons`:**

```python
@lru_cache(maxsize=1)
def _load_municipality_polygons() -> dict[str, Any]:
    table = _read_municipality_table()
    names = set(table.schema.names)
    schema = _resolve_schema(names)              # ← substitui os 4 _column() calls
    code_col   = schema["code"]
    name_col   = schema["name"]
    uf_col     = schema["uf"]
    state_col  = schema["state"]
    region_col = schema["region"]
    # ... resto igual
```

**Fazer o mesmo em `_load_municipality_points`.**

**Remover as chamadas individuais a `_column` e `_optional_column`** para as 4 colunas principais (manter apenas para colunas de geometria e coordenadas que não têm dualidade).

### Validação esperada

- Com parquet canônico (`cod_ibge`): funciona normalmente.
- Com parquet legado (`CD_MUN`) sem env var: `ValueError` com mensagem clara citando `SACS_GEO_LEGACY_SCHEMA=1`.
- Com parquet legado + `SACS_GEO_LEGACY_SCHEMA=1`: funciona normalmente.
- Com parquet sem nenhuma das colunas: `ValueError` listando colunas encontradas.

---

## 6. Tarefa Pendente — S1.2: Registrar convenção em `decisions.md`

**Arquivo:** `src/sacs_core/docs/decisions.md` (ou `painel_synth/docs/decisions.md`)

Adicionar entrada documentando:
- Schema canônico escolhido: `cod_ibge`, `uf_sigla`, `cod_uf`, `cod_rgint` (alinhado ao guia DuckDB)
- Razão: consistência com `mapconv` e com o guia `guia-geoparquet-duckdb-plotly.md`
- Schema legado: aceito via `SACS_GEO_LEGACY_SCHEMA=1` para retrocompatibilidade

---

## 7. Tarefa Pendente — Executar Testes e Verificar DoD

### Comando de execução

```powershell
cd C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth
.venv\Scripts\Activate.ps1
pytest tests/ -v --tb=short 2>&1
```

### Definition of Done completo

- [ ] `pytest tests/` verde — todos os existentes + novos
- [ ] `ruff check painel_synth/` verde
- [ ] `shiny run apps/panel/app.py` sobe sem erro com banco apagado (testar deletando `data/runtime/sacs.sqlite`)
- [ ] Banner "DADOS SINTÉTICOS" visível na aba Avaliação
- [ ] `grep_search "SEVERITY_ORDER = "` retorna exatamente **1** ocorrência (em `severity.py`)
- [ ] Cobertura de `db.py` e `choropleth.py` ≥ 80%
- [ ] Nenhuma chamada a `seed_database()` dentro de função reativa
- [ ] WAL files (`.sqlite-wal`, `.sqlite-shm`) aparecem em `data/runtime/` após startup
- [ ] S1.2 implementado: parquet legado sem env var lança `ValueError` com mensagem clara

---

## 8. Itens Descartados (não implementar)

| Item | Por quê descartado |
|------|-------------------|
| `INSERT OR REPLACE` → `ON CONFLICT DO UPDATE` | Código já usava `ON CONFLICT DO UPDATE` — falso positivo do agente arquiteto |
| `alert_id` → UUID v7 | Fora de escopo do MVP sintético; mover para plano da Fase 2 |
| Cache distribuído (Redis) para polígonos | Fora de escopo Tier 0 |
| SQLite → PostgreSQL | Já planejado em "Fora da v1" no README do projeto |
| Corrigir `observed` circular do HHWS | Depende de dado real DATASUS — Fase 2 |
| `_latest_alerts` configurável (S1.3) | Opcional, baixa prioridade |

---

## 9. Referência Rápida — Arquivos Chave

| Arquivo | Papel |
|---------|-------|
| `src/sacs_core/severity.py` | **NOVO** — fonte única de SEVERITY_ORDER/RANK/LABELS |
| `src/sacs_core/db.py` | Persistência SQLite com WAL e guard de inicialização |
| `src/sacs_core/hhws.py` | Algoritmo HHWS puro (stdlib, sem numpy) — **não modificar** |
| `src/sacs_core/schemas.py` | Pydantic AlertRecord — **não modificar** |
| `src/sacs_core/geo/loader.py` | Lê GeoParquet → FeatureCollection — **S1.2 pendente aqui** |
| `src/sacs_core/geo/choropleth.py` | Helpers de coloração do mapa |
| `apps/panel/app.py` | App Shiny principal — todas as correções aplicadas |
| `apps/panel/www/forest_canopy.css` | Tema CSS — novos estilos adicionados |
| `tests/test_db.py` | **NOVO** — testes de integração SQLite |
| `tests/test_choropleth.py` | **NOVO** — testes de choropleth helpers |
| `data/municipios.parquet` | GeoParquet com 5.573 municípios (externo ao repo, via mapconv) |
