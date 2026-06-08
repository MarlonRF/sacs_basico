# Plano B — Ajuste do painel SACS: páginas "Explorar dados" e "Análise" (DLNM)

> **Para quem implementa (Codex/outra IA):** este plano é executado **no painel**
> (`C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth`). O painel **apenas lê** os
> artefatos prontos gerados pelo Plano A (em `painel_synth/data/analysis/`) e os desenha
> em Plotly. **Não** importe `statsmodels`/`patsy` aqui; o runtime deve permanecer leve
> (só `pandas`/`pyarrow`/`plotly`, já presentes). Se os artefatos não existirem, as páginas
> devem subir com um **fallback gracioso** (sem quebrar o painel).

- **Projeto-alvo:** `C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth`
- **Arquivo principal:** `apps/panel/app.py`
- **CSS:** `apps/panel/www/forest_canopy.css`
- **Stack:** Shiny for Python + shinywidgets + Plotly (já em uso no painel).

---

## 0. Contrato de entrada (vem do Plano A)

Pasta `painel_synth/data/analysis/`:

| Arquivo | Esquema |
|---|---|
| `raw_bins.parquet` | `temp_media, obitos_medios` |
| `rr_surface.parquet` | `exposure, lag, rr, rr_lo, rr_hi` |
| `rr_cumulative.parquet` | `exposure, rr, rr_lo, rr_hi` |
| `lag_at_extreme.parquet` | `lag, rr, rr_lo, rr_hi` |
| `validation.parquet` | `exposure, rr_fitted, rr_true` |
| `meta.json` | `mmt, reference, p01, p99, p995, n_obs, scale, temp_col, generator_profile, dgp_params, attributable{an,af,an_heat,an_cold,...}, analysis_municipio{...}, municipios[...], date_range{...}, seed, gerado_em` |
| `explore_summary.json` | `n_municipios, n_dias, date_range, clima{var:{mean,std,min,p25,p50,p75,max}}, sus{total_obitos, obitos_dia_media, total_internacoes, internacoes_dia_media}, sazonalidade{temp_mensal:[12], obitos_mensal:[12]}, skill:[{lead, sigma}...]` |

> Gráfico 2 (superfície) e Gráfico 3 (lag 0) derivam de `rr_surface.parquet`
> (Gráfico 3 = filtro `lag == 0`). Os demais têm arquivo próprio.

---

## 1. Estrutura final de navegação

Navbar (`ui.page_navbar`), nesta ordem:

```
Home | Municípios | Explorar dados | Análise | Sobre
```

- **"Explorar dados"** é **nova** (entre Municípios e Análise).
- **"Avaliação"** é **renomeada para "Análise"**: passa a hospedar os 6 gráficos DLNM
  (substituindo o `_dlnm_placeholder()`); as métricas HHWS + matriz de contingência
  **atuais** descem para uma **seção secundária** dentro de "Análise".
- O `id` do navbar permanece `main_nav`. **Atenção:** o rótulo da aba é também o valor
  retornado por `input.main_nav()`. Hoje o código usa `page_active("Municipios")` e
  `page_active("Avaliacao")` (sem acento). Padronize: use rótulos **sem acento** nas
  `ui.nav_panel("...")` para casar com as strings de `page_active(...)`, OU atualize as
  strings. Recomendado: rótulos exibidos com acento e uma constante interna — porém o
  Shiny usa o texto do título como valor. **Solução robusta:** manter títulos
  `"Explorar dados"` e `"Analise"` (e ajustar `page_active("Avaliacao")` →
  `page_active("Analise")`). Verifique todas as 3 ocorrências de `"Avaliacao"` em
  `app.py` (efeitos `_update_eval_uf_choices`, `_update_eval_muni_choices`, e o
  `nav_panel`).

---

## 2. Módulos novos (panel-safe — só pandas/plotly)

### 2.1 `src/sacs_core/analysis/__init__.py`
Vazio e **import-leve** (não importar nada pesado).

### 2.2 `src/sacs_core/analysis/artifacts.py` — leitor + fallback
```python
from pathlib import Path
import json
import pandas as pd

ANALYSIS_DIR = Path(__file__).resolve().parents[3] / "data" / "analysis"  # validar o nível!

def _exists() -> bool: ...
def load_meta() -> dict | None: ...            # None se ausente
def load_explore_summary() -> dict | None: ...
def load_raw_bins() -> pd.DataFrame | None: ...
def load_rr_surface() -> pd.DataFrame | None: ...
def load_rr_cumulative() -> pd.DataFrame | None: ...
def load_lag_at_extreme() -> pd.DataFrame | None: ...
def load_validation() -> pd.DataFrame | None: ...
def artifacts_available() -> bool: ...         # True se os 7 arquivos existem
```
- Caminho configurável por env `SACS_ANALYSIS_DIR` (fallback para `data/analysis`).
- Todo loader retorna `None` se o arquivo não existe (sem exceção) → habilita fallback na UI.
- Cache leve com `functools.lru_cache` (os arquivos são estáticos no runtime).

### 2.3 `src/sacs_core/analysis/charts.py` — construtores Plotly puros
Cada função recebe DataFrame(s) + `meta` e devolve `go.Figure`. Usar `template="plotly_white"`,
`height` ~ 380–460, `margin` compacto. Paleta coerente com o painel (laranja/vermelho para
calor; roxo para cumulativo; cinza para referência). Helpers comuns:
`_ci_band(fig, x, lo, hi, color)` (duas traces: `lo` invisível + `hi` com `fill="tonexty"`),
`_ref_lines(fig, mmt)` (`add_hline(y=1, line_dash="dash")`, `add_vline(x=mmt, line_dash="dash", line_color="#10B981")`).

Funções (uma por gráfico):

1. `fig_raw_bins(raw_bins, meta)` — `go.Scatter(mode="lines+markers")` (x=`temp_media`, y=`obitos_medios`) + `add_vline(mmt)`. Títulos de eixo: "temperatura média do bin (°C)", "óbitos médios diários".
2. `fig_rr_surface(rr_surface, meta)` — pivot `index=lag, columns=exposure, values=rr`; `go.Contour(z=..., x=exposure, y=lag, colorscale="Magma", colorbar_title="RR", contours_coloring="heatmap")` + `add_vline(mmt, line_color="white")`. Eixos: "temperatura média (°C)", "lag (dias)".
3. `fig_lag0(rr_surface, meta)` — filtrar `rr_surface[rr_surface.lag == 0]`; linha vermelha + banda IC + `_ref_lines`. Eixos: "temperatura média (°C)", "RR".
4. `fig_cumulative(rr_cumulative, meta)` — linha roxa + banda IC + `_ref_lines` + `add_vline(meta["p99"], line_dash="dot", line_color="#EF4444")` rotulado p99. Eixos: "temperatura média (°C)", "RR cumulativo".
5. `fig_lag_at_extreme(lag_at_extreme, meta)` — `mode="lines+markers"` laranja + banda IC + `add_hline(y=1)`. Eixos: "lag (dias)", "RR". Título inclui `f\"{meta['p99']:.1f} °C\"`.
6. `fig_validation(validation, meta)` — duas linhas: `rr_fitted` (roxo, sólido) e `rr_true` (preto, tracejado) + `_ref_lines`. Eixos: "temperatura média (°C)", "RR cumulativo". Legenda: "DLNM ajustado" / "estrutura do gerador".

Construtores do Explorar:
7. `fig_seasonality(explore)` — `go.Scatter` da `sazonalidade.temp_mensal` (12 meses) com eixo y secundário opcional para `obitos_mensal`. Eixos: "mês", "temperatura média (°C)".
8. `fig_forecast_skill(explore)` — `go.Scatter(mode="lines+markers")` de `sigma` por `lead` (1..7). Eixos: "lead (dias à frente)", "incerteza σ (°C)".

> Sem dados (`df is None`), retornar `_empty_figure("Dados de análise não gerados")`
> (já existe `_empty_figure` em `app.py`; mova-o ou replique).

---

## 3. Página "Explorar dados"

`ui.nav_panel("Explorar dados", ...)` com:

1. **Banner sintético** (reusar o estilo `synthetic-warning-banner` já existente):
   "Dados sintéticos — gerados pelo climasus_synth (DGP DLNM-like). Não usar para decisão real."
2. **Cards KPI** (4): Total de óbitos, Total de internações, Nº de municípios, Período
   (`date_range`). Reusar `_kpi_card`.
3. **Bloco Clima/meteorologia:** tabela-resumo (uma linha por variável de
   `explore["clima"]`: média, desvio, mín, p25, mediana, p75, máx) + `output_widget("explore_seasonality")` (ciclo sazonal).
4. **Bloco SUS:** texto/markdown com média diária de óbitos e internações + o `obitos_mensal` (pode reaproveitar `fig_seasonality` com eixo secundário).
5. **Bloco Previsão:** `output_widget("explore_skill")` (skill decay) + helper.
6. Cada bloco com um **"Como interpretar"** (ver §6 — usar `ui.accordion`/`ui.accordion_panel` ou um `<details>`).

Server: `@render_widget` para `explore_seasonality` e `explore_skill`; `@render.ui` para a
tabela-resumo e os KPIs (a partir de `load_explore_summary()`); fallback se `None`.

---

## 4. Página "Análise" (renomeia "Avaliação")

Layout (de cima para baixo):

1. **Cabeçalho + nota de proveniência** (de `meta`): município de análise
   (`analysis_municipio.nome/uf`, população, óbitos/dia médios), período, MMT, perfil do
   gerador. + banner sintético.
2. **Os 6 gráficos** em grade (2 colunas; superfície pode ocupar largura total). Cada um em
   um `ui.card` com `card_header` (título) + `output_widget(...)` + **"Como interpretar"**
   (accordion fechado por padrão). IDs sugeridos:
   `dlnm_raw_bins`, `dlnm_surface`, `dlnm_lag0`, `dlnm_cumulative`, `dlnm_lag_extreme`, `dlnm_validation`.
3. **Cards de carga atribuível** (de `meta["attributable"]`): AN total, AF (%), AN calor,
   AN frio (com IC). Reusar `_kpi_card`/`_metric_card`.
4. **Seção secundária "Validação interna do classificador HHWS"**: mover para cá os
   `output_ui("evaluation_metrics")` + `output_ui("confusion_matrix")` + os selects
   `eval_uf`/`eval_muni` + `evaluation_banner` que hoje estão na aba "Avaliação". Manter o
   comportamento atual (nada de regressão).

Server:
- Para cada gráfico, um `@render_widget` que chama o construtor de `charts.py` com o(s)
  DataFrame(s) de `artifacts.py`. Se `artifacts_available()` for falso, renderizar
  `_empty_figure(...)` e mostrar, no topo da página, um aviso:
  *"Artefatos de análise não encontrados. Rode `build_dlnm_artifacts.py` (Plano A) e
  copie a saída para `data/analysis/`."*
- Manter os efeitos/saídas HHWS existentes, só trocando a página onde aparecem e a string
  `page_active("Avaliacao")` → `page_active("Analise")`.

---

## 5. CSS (`forest_canopy.css`)

Adicionar (reaproveitando variáveis já definidas):
- `.analysis-grid { display:grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap:18px; }`
  e `.analysis-grid .full { grid-column: 1 / -1; }` (para a superfície).
- `.chart-card .shiny-bound-output, .chart-card .html-fill-item { height: 100%; }` e
  `min-height` ~ 420px para os cards de gráfico.
- `.how-to { background:#F8FAFC; border:1px solid var(--forest-border); border-radius:8px;
  padding:10px 14px; font-size:0.9rem; color:var(--forest-muted); }`
- `.explore-summary-table` reusar `.sacs-table`.
- Responsivo: em `max-width: 900px`, `.analysis-grid { grid-template-columns: 1fr; }`.

---

## 6. Textos dos helpers "Como interpretar" (copiar literalmente — PT-BR)

**Explorar — Clima/meteorologia:**
> Resumo estatístico das séries climáticas sintéticas dos municípios selecionados
> (média diária). A temperatura média diária é a variável usada no modelo DLNM. O ciclo
> sazonal mostra a média de cada mês — em capitais amazônicas a amplitude é baixa, com pico
> de calor no fim da estação seca.

**Explorar — SUS:**
> Contagens diárias sintéticas de óbitos e internações por município, geradas a partir da
> temperatura por um processo conhecido (DGP). Os totais e médias servem para dimensionar a
> base; não representam dados reais do DataSUS.

**Explorar — Previsão:**
> Incerteza (desvio-padrão do ensemble) da previsão de temperatura por horizonte. A
> incerteza cresce com o lead (D+1 mais confiável que D+7) — é o "skill decay" típico de
> previsão numérica de tempo.

**Gráfico 1 — Exploração bruta:**
> Cada ponto é a média de óbitos diários dos dias cuja temperatura média caiu naquela faixa.
> É uma leitura **descritiva** (ignora defasagem, sazonalidade e dia da semana): se já
> aparece um "U/J" com mínimo perto da MMT (linha verde), o sinal está nos dados. O DLNM
> adiante extrai esse efeito controlando os fatores de confusão.

**Gráfico 2 — Superfície DLNM:**
> Mapa de calor do risco relativo (RR) para cada combinação de temperatura (eixo x) e
> defasagem em dias (eixo y), tomando a MMT como referência (RR=1, linha branca). Cores mais
> quentes = risco maior. Espera-se RR alto à direita da MMT (calor) e nos primeiros lags
> (0–3 dias): o calor mata cedo, não com semanas de atraso.

**Gráfico 3 — Fatia 1, lag 0 (efeito imediato):**
> Curva exposição-resposta no **mesmo dia** (lag 0). Mostra como o risco de óbito naquele dia
> muda com a temperatura, contra a MMT (RR=1). A faixa sombreada é o IC 95%. Útil para a
> pergunta "o que acontece hoje".

**Gráfico 4 — Fatia 2, cumulativa 0–21:**
> Risco relativo **acumulado** ao longo de 0 a 21 dias após a temperatura indicada, contra a
> MMT (RR=1). É o número de política pública: o impacto total de um dia extremo integrado em
> três semanas. A linha pontilhada marca o p99 (calor extremo); a faixa é o IC 95%. RR=1,3
> significa ~30% mais óbitos acumulados.

**Gráfico 5 — Fatia 3, lag-resposta no calor extremo:**
> Para a temperatura no p99, como o risco se distribui ao longo dos dias seguintes. O pico
> nos lags 0–3 e a queda depois indicam **quando** os protocolos de mitigação precisam agir —
> antes ou no início do evento.

**Gráfico 6 — Validação (ajustado vs. gerador):**
> Como nós mesmos geramos os dados, conhecemos a curva "verdadeira" do risco
> (`rr_temperature` do DGP, linha preta tracejada). Se o DLNM ajustado (roxo) acompanha essa
> curva — mesma direção, mesmo mínimo na MMT, escala próxima — o método está recuperando o
> sinal corretamente. Não exige coincidência ponto a ponto (há ruído Poisson e suavização
> por splines).

**Cards de carga atribuível:**
> AN = número de óbitos atribuíveis à temperatura (vs. MMT) no período; AF = a fração
> correspondente. Separados em calor e frio (método Gasparrini & Leone). Intervalos por
> Monte Carlo sobre os coeficientes.

---

## 7. Testes (`tests/`) e verificação

1. `tests/test_analysis_charts.py`: cada `fig_*` retorna `go.Figure` com o nº esperado de
   traces (ex.: validação = 2 linhas; fatias = linha + 2 traces de banda) a partir de
   DataFrames-fixture mínimos.
2. `tests/test_artifacts.py`: loaders retornam `None` quando a pasta não existe (fallback);
   retornam DataFrame quando há fixtures.
3. Estender `tests/test_panel.py`: navbar tem 5 abas; a página "Análise" renderiza sem
   exceção com e sem artefatos; as saídas HHWS continuam presentes (sem regressão).
4. **Fixtures:** criar parquet/JSON mínimos em `tests/fixtures/analysis/` para os testes não
   dependerem do Plano A.
5. **Verificação manual (Playwright ou navegador):** abrir "Explorar dados" e "Análise",
   confirmar 6 gráficos + helpers, 0 erros no console. `pytest` e `ruff check .` limpos.

---

## 8. Não-regressão (cuidados)

- **Engine do mapa:** não tocar na lógica `MAP_ENGINE` (plotly/maplibre) nem em `sacs_map.js`.
- **Footer/Sobre:** intactos.
- **HHWS:** os cálculos (`hhws.evaluate_hhws`), selects `eval_uf`/`eval_muni` e a matriz
  continuam funcionando — só mudam de página e a string de `page_active`.
- **Sem deps novas** no `pyproject` do painel. `pandas`/`pyarrow`/`plotly` já cobrem tudo.
- **Fallback:** com `data/analysis/` vazio, o painel sobe e mostra avisos (não levanta exceção).

---

## 9. Checklist de aceite (Plano B)

- [ ] Navbar = `Home | Municípios | Explorar dados | Análise | Sobre`.
- [ ] "Explorar dados": banner + 4 KPIs + tabela clima + ciclo sazonal + skill + helpers.
- [ ] "Análise": 6 gráficos Plotly + helpers + cards de carga atribuível + seção HHWS preservada.
- [ ] Runtime sem `statsmodels`/`patsy`; só lê `data/analysis/`.
- [ ] Sem artefatos → fallback gracioso (painel não quebra).
- [ ] `tests/` (charts, artifacts, panel) passam; `ruff` limpo; 0 erro de console.
