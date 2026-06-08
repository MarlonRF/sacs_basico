---
title: "Revisão do painel — correções críticas e dívida estrutural"
executor: "Codex"
status: "proposto"
data: "2026-06-05"
origem: "Revisão multi-agente (Backend Engineer + Test Engineer + Software Architect)"
---

# Revisão do painel SACS — correções críticas

**Objetivo:** corrigir bugs confirmados e dívida estrutural identificada pela revisão dos
agentes, sem alterar o comportamento funcional do MVP. **Não cria novas features.** Pré-requisito
para qualquer demonstração externa e para a Fase 2 (dados reais).

**Escopo:** [apps/panel/app.py](../../apps/panel/app.py), [src/sacs_core/db.py](../../src/sacs_core/db.py),
[src/sacs_core/geo/choropleth.py](../../src/sacs_core/geo/choropleth.py),
[src/sacs_core/geo/loader.py](../../src/sacs_core/geo/loader.py), [tests/](../../tests/).

**Fora de escopo:** migração para PostgreSQL, cache distribuído de polígonos, integração
DATASUS/INMET (Fase 2), refatoração de `synthetic.py`, alteração da lógica HHWS.

---

## Sprint 0 — Correções críticas (bloqueia demos externas)

### S0.1 — Ativar WAL mode no SQLite

**Problema:** `connect()` abre o SQLite em journal `DELETE` (padrão). Com `invalidate_later(30)`
em múltiplas sessions, leituras concorrentes durante uma escrita disparam
`OperationalError: database is locked`.

**Mudança:** em [src/sacs_core/db.py](../../src/sacs_core/db.py), função `connect()`:

```python
def connect(settings: Settings | None = None) -> sqlite3.Connection:
    settings = settings or get_settings()
    path = settings.sqlite_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn
```

**Validação:** `pytest tests/` (todos os testes existentes seguem passando) +
verificar `data/runtime/*.sqlite-wal` aparece após escrita.

---

### S0.2 — Corrigir `KeyError` em `_highest_severity`

**Problema:** `max(values, key=lambda v: SEVERITY_ORDER[str(v)])` crasheia o painel inteiro
se algum alerta tiver severity inválida ou nula.

**Mudança:** em [apps/panel/app.py](../../apps/panel/app.py), função `_highest_severity`:

```python
def _highest_severity(values: pd.Series) -> str:
    valid = [str(v) for v in values if str(v) in SEVERITY_ORDER]
    if not valid:
        return "-"
    return max(valid, key=lambda v: SEVERITY_ORDER[v])
```

**Validação:** teste novo em `tests/test_panel.py` cobrindo: série vazia, série só com
inválidos, série mista (inválido + válido).

---

### S0.3 — Unificar `SEVERITY_ORDER` em fonte única

**Problema:** `SEVERITY_ORDER` aparece em `app.py` (0–4) e `choropleth.py` (0–4), e
`SEVERITY_RANK` (1–5) também em `choropleth.py`. Risco de divergência.

**Mudança:**

1. Criar `src/sacs_core/severity.py`:
   ```python
   """Single source of truth for alert severity ordering and labels."""
   from __future__ import annotations

   SEVERITY_ORDER = {"green": 0, "yellow": 1, "orange": 2, "red": 3, "extreme": 4}
   SEVERITY_RANK = {"green": 1, "yellow": 2, "orange": 3, "red": 4, "extreme": 5}
   SEVERITY_LABELS = {
       "green": "Normal", "yellow": "Atencao", "orange": "Aviso",
       "red": "Emergencia", "extreme": "Extrema",
   }
   ```

2. Em `app.py` e `geo/choropleth.py`: remover as definições locais e importar
   `from sacs_core.severity import SEVERITY_ORDER, SEVERITY_RANK, SEVERITY_LABELS`.

3. `sacs_core/__init__.py`: re-exportar para conveniência (opcional).

**Validação:** `grep_search` confirma que `SEVERITY_ORDER = {` aparece exatamente
**uma vez** no projeto. `pytest tests/` verde.

---

### S0.4 — Banner de aviso "DADOS SINTÉTICOS" na aba Avaliação

**Problema:** as métricas Sensibilidade/Especificidade/PPV/PSS são **circulares** (predicted
e observed derivam ambos de `excess_mort_pct`). Um observador externo pode interpretá-las
como capacidade preditiva real do sistema.

**Mudança:** em [apps/panel/app.py](../../apps/panel/app.py), output `evaluation_metrics()`,
prepender ao retorno:

```python
banner = ui.tags.div(
    ui.tags.strong("Dados sinteticos — metricas para validacao interna"),
    ui.tags.p(
        "As metricas abaixo medem consistencia interna do gerador sintetico, "
        "nao a capacidade preditiva do sistema. "
        "Nao utilizar para tomada de decisao clinica ou de saude publica.",
        class_="banner-text",
    ),
    class_="synthetic-warning-banner",
)
```

Adicionar estilo correspondente em [apps/panel/www/forest_canopy.css](../../apps/panel/www/forest_canopy.css):
borda esquerda âmbar (`#F59E0B`), fundo claro, padding generoso.

**Validação:** abrir aba "Avaliacao" no painel — banner visível acima das métricas.

---

### S0.5 — Separar `init_database()` do ciclo CRUD

**Problema:** `list_alerts`, `latest_alert` e `upsert_alerts` chamam `init_database()`
internamente. Cada query executa `executescript(SCHEMA_SQL)` + `PRAGMA table_info`.

**Mudança:** em [src/sacs_core/db.py](../../src/sacs_core/db.py):

```python
_initialized_paths: set[Path] = set()

def _ensure_initialized(settings: Settings) -> None:
    if settings.sqlite_path in _initialized_paths:
        return
    _do_init(settings)
    _initialized_paths.add(settings.sqlite_path)

def init_database(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    _ensure_initialized(settings)
    return settings.sqlite_path
```

E nas funções CRUD, substituir `init_database(settings)` por `_ensure_initialized(settings or get_settings())`.

**Cuidado:** o set é por processo Python. Testes que criam SQLites temporários precisam
reusar `Settings` consistente — já é o padrão atual via `tmp_path`.

**Validação:** `pytest tests/` verde. Adicionar teste que conta chamadas a
`executescript` via mock e confirma que ela ocorre apenas uma vez para o mesmo path.

---

### S0.6 — Remover `seed_database()` da reactive chain

**Problema:** `_alert_records()` chama `seed_database()` se banco vazio. Duas sessions
abrindo ao mesmo tempo com banco vazio executam o seed em paralelo (TOCTOU clássico).
Responsabilidade arquiteturalmente errada — UI não deve popular dados.

**Mudança:** em [apps/panel/app.py](../../apps/panel/app.py):

```python
# No nível de módulo, ANTES de criar app_ui:
def _bootstrap_db_once() -> None:
    """Seed empty DB at startup. Idempotent."""
    if not list_alerts(limit=1):
        seed_database()

_bootstrap_db_once()

# Em _alert_records, remover o fallback:
def _alert_records(limit: int = 10_000) -> list[AlertRecord]:
    return list_alerts(limit=limit)
```

**Validação:** subir o painel com banco apagado — primeiro request retorna dados.
Subir 3 sessions simultâneas — sem `OperationalError`, sem duplicação no banco.

---

### S0.7 — Consolidar `evaluate_hhws()` em reactive.calc

**Problema:** `evaluation_metrics` e `confusion_matrix` chamam `evaluate_hhws()` separadamente
com os mesmos inputs.

**Mudança:** em [apps/panel/app.py](../../apps/panel/app.py), no `server()`:

```python
@reactive.calc
def hhws_metrics() -> dict | None:
    df = alerts_df()
    if df.empty:
        return None
    predicted = (df["severity_rank"] >= SEVERITY_ORDER["yellow"]).tolist()
    observed = (df["excess_mort_pct"] > 10).tolist()
    return hhws.evaluate_hhws(predicted, observed)
```

E ambos os outputs consomem `hhws_metrics()`.

**Validação:** `pytest tests/` verde. Comportamento visual idêntico.

---

### S0.8 — Corrigir bug do colorscale `extreme` (intervalo zero)

**Problema:** em `_severity_colorscale()`, na última iteração (`rank=5`), `start = 1.0` e
`end = 1.0` — `extreme` ocupa intervalo de largura zero, pode não aparecer.

**Mudança:** em [apps/panel/app.py](../../apps/panel/app.py):

```python
def _severity_colorscale() -> list[list[Any]]:
    colors = [
        geo.NO_ALERT_HEX,
        geo.SEVERITY_HEX["green"],
        geo.SEVERITY_HEX["yellow"],
        geo.SEVERITY_HEX["orange"],
        geo.SEVERITY_HEX["red"],
        geo.SEVERITY_HEX["extreme"],
    ]
    n = len(colors)  # 6
    scale: list[list[Any]] = []
    for rank, color in enumerate(colors):
        scale.append([rank / n, color])
        scale.append([(rank + 1) / n, color])
    return scale
```

E ajustar o trace para `zmin=0, zmax=n` (ou seja, `zmax=6`).

**Validação:** visualmente — alerta extreme aparece com a cor `#7F1D1D` no mapa.

---

### S0.9 — Aviso de truncamento na tabela de municípios

**Problema:** `_html_table` faz `df.head(150)` silenciosamente. Usuário não sabe que
há registros ocultos.

**Mudança:** em [apps/panel/app.py](../../apps/panel/app.py), função `_html_table`:

```python
def _html_table(df: pd.DataFrame) -> ui.Tag:
    if df.empty:
        return ui.tags.p("Nenhum registro disponivel.", class_="empty-state")
    total = len(df)
    limit = 150
    shown = min(limit, total)
    # ... constrói header e rows usando df.head(limit) ...
    table = ui.tags.table(ui.tags.thead(header), ui.tags.tbody(*rows), class_="sacs-table")
    if total > limit:
        notice = ui.tags.p(
            f"Exibindo {shown} de {total} registros. Use os filtros para refinar.",
            class_="truncation-notice",
        )
        return ui.tags.div(table, notice)
    return table
```

Adicionar estilo `.truncation-notice` em `forest_canopy.css` (texto cinza, italic, margem).

**Validação:** filtro "Todas / Todas" mostra aviso "Exibindo 150 de 540".

---

### S0.10 — `latest_alert_card` usa reactive chain

**Problema:** output `latest_alert_card` chama `latest_alert()` direto, fora da reactive
chain — pode ficar dessincronizado dos demais componentes.

**Mudança:** em [apps/panel/app.py](../../apps/panel/app.py), output `latest_alert_card`:

```python
@output
@render.ui
def latest_alert_card():
    records = alert_records()
    if not records:
        return ui.tags.p("Nenhum alerta disponivel.", class_="empty-state")
    alert = records[0]
    # ... resto idêntico ...
```

**Validação:** todos os componentes atualizam no mesmo tick de `invalidate_later`.

---

## Sprint 1 — Testes e contratos

### S1.1 — Novos testes para cobrir gaps críticos

**Arquivos a criar/expandir:**

- **`tests/test_db.py`** (novo): round-trip de `upsert_alerts → list_alerts`, banco vazio retorna `[]`, `latest_alert` retorna `None`, upsert reaplica corretamente o `ON CONFLICT DO UPDATE`, `init_database` executado uma única vez (via mock).

- **`tests/test_choropleth.py`** (novo): `_latest_alerts` com lista vazia, único elemento, dois timestamps diferentes, dois alertas com timestamp idêntico (ambos devem ser retornados); `severity_ranks` sem alertas retorna `z=0` para todos os municípios; `choropleth_features` com `level` inválido lança `ValueError`.

- **`tests/test_hhws.py`** (expandir): correção low-RH (`r<13`, `80≤t≤112`) — exatamente o caso seca amazônica; correção high-RH (`r>85`, `80≤t≤87`); fronteiras exatas do domínio (`-10.0`, `65.0`, `RH=0`, `RH=100`); `evaluate_hhws` com `observed` todo `False` (documenta `pss=NaN` ou exige correção); `quantile` com `None`/`NaN` na sequência.

- **`tests/test_schemas.py`** (expandir): código com 6 dígitos (deve falhar), com 8 dígitos (deve falhar), com letras (deve falhar), com leading zeros (`"0123456"` deve passar); `valid_to == valid_from` deve falhar; `expected_hospitalizations` negativo deve falhar.

- **`tests/test_panel.py`** (expandir): `_highest_severity` com série vazia, com inválido, com mistura; `_filtered_alerts` com "Todas/Todas", com UF inexistente, com severidade existente.

**Validação:** `pytest tests/ -v` — todos verdes. Cobertura de `sacs_core/db.py`,
`sacs_core/geo/choropleth.py` sai de 0% para ≥80%.

---

### S1.2 — Contratar schema do GeoParquet

**Problema:** `loader.py` aceita tanto `CD_MUN` quanto `cod_ibge`. Falha silenciosa se
ambiente de produção usar coluna diferente do de desenvolvimento.

**Mudança:**

1. Definir convenção canônica em [docs/decisions.md](../decisions.md): **`cod_ibge`/`uf_sigla`** (alinhado ao guia DuckDB existente).
2. Em [loader.py](../../src/sacs_core/geo/loader.py), tornar o suporte ao schema legado opt-in via env var `SACS_GEO_LEGACY_SCHEMA=1`. Sem ela, exigir o schema canônico e lançar erro explícito com mensagem clara.
3. Documentar no [README.md](../../README.md) qual schema é esperado.

**Validação:** parquet com schema legado sem a env var → erro claro citando colunas esperadas.

---

### S1.3 — `_latest_alerts` configurável (opcional, baixa prioridade)

**Problema:** filtra silenciosamente 97% dos dados. Adequado para snapshot atual; ruim para análise temporal.

**Mudança:** parâmetro `as_of: datetime | None = None` em `_latest_alerts` e
`_aggregate_to_municipality`. Sem mudança de UI nesta fase — apenas tornar
explícito no código que o filtro existe.

**Validação:** docstring clara; teste cobre `as_of=None` (último dia) e `as_of=datetime(...)`.

---

## Itens descartados após verificação

| Item original | Por quê descartado |
|---|---|
| Substituir `INSERT OR REPLACE` por `ON CONFLICT DO UPDATE` | Código já usa `ON CONFLICT DO UPDATE` — falso positivo do agente |
| `alert_id` → UUID v7 | Fora de escopo do MVP sintético; mover para plano da Fase 2 |
| Cache distribuído de polígonos (Redis) | Fora de escopo do Tier 0; mover para plano de produção |
| Migração SQLite → PostgreSQL | Já planejado em "Fora da v1" no [README](README.md) |
| Corrigir `observed` circular do HHWS | Depende de dado real DATASUS — Fase 2 |

---

## Sequência de execução recomendada

1. **S0.1** (WAL) + **S0.3** (severity unificada) — base segura, baixo risco
2. **S0.2** (`_highest_severity`) + **S0.7** (consolidar metrics) + **S0.8** (colorscale) + **S0.9** (truncamento) + **S0.10** (reactive chain) — todas independentes, podem ser commitadas juntas
3. **S0.4** (banner sintético) — mudança visual, validar antes de qualquer demo
4. **S0.5** (init_database) + **S0.6** (seed fora da UI) — mudam fluxo de bootstrap, validar com banco apagado
5. **S1.1** (testes) — fechar os gaps de cobertura
6. **S1.2** (schema contratado) — antes da Fase 2
7. **S1.3** (opcional) — pode ficar para depois

---

## Definition of Done

- [ ] `pytest tests/` verde (todos os existentes + novos)
- [ ] `ruff check painel_synth/` verde
- [ ] `shiny run apps/panel/app.py` sobe sem erro com banco apagado
- [ ] Banner "DADOS SINTÉTICOS" visível na aba Avaliação
- [ ] `grep_search "SEVERITY_ORDER = "` retorna exatamente **1** ocorrência (em `severity.py`)
- [ ] Cobertura de `db.py` e `choropleth.py` ≥ 80%
- [ ] Nenhuma chamada a `seed_database()` dentro de função reativa
- [ ] WAL files (`.sqlite-wal`, `.sqlite-shm`) aparecem em `data/runtime/`

---

## Esforço estimado

| Bloco | Esforço |
|---|---|
| Sprint 0 (S0.1 – S0.10) | ~1.5 dias |
| Sprint 1 (S1.1 – S1.3) | ~2 dias |
| **Total** | **~3.5 dias** |
