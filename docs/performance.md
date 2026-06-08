# Otimizações de desempenho — gráficos e mapas

Técnicas/algoritmos usados para o painel carregar rápido. Duas frentes: **mapas**
(geometria pesada) e **gráficos Plotly** (muitos charts por página). O histórico detalhado
das decisões de mapa está em [`decisions.md`](decisions.md); aqui fica o resumo das técnicas
+ a documentação completa da otimização dos gráficos.

---

## 1. Mapas

O gargalo natural de um mapa de ~5573 municípios é **trafegar e desenhar a geometria**. As
técnicas abaixo atacam exatamente isso.

### 1.1 Vector tiles (PMTiles) renderizados no navegador — engine `maplibre` (Tier 2/3)

O ganho principal, e o motivo de o mapa "carregar muito rápido".

- A geometria **nunca** é montada no servidor nem trafega pelo websocket. É servida como
  **PMTiles** (vector tiles) e o **MapLibre GL JS** rasteriza no navegador.
- Por snapshot, só um payload minúsculo `{cod_ibge: hex}` cruza o fio, aplicado por
  `map.setFeatureState(...)` — o navegador recolore os polígonos que já tem.
- **Pan/zoom carrega só os tiles visíveis** (nível de detalhe — LOD — embutido por zoom).
- Tiles servidos com **HTTP Range (206)** → o cliente busca só os bytes necessários (requisito
  do PMTiles). Dev: `App(static_assets={"/geo": data/tiles})`. Prod: GCS + Cloud CDN.
- Bridge Shiny↔JS: servidor→cliente via `session.send_custom_message`; cliente→servidor via
  `Shiny.setInputValue(..., {priority:'event'})`, com handshake de "mapa pronto".

### 1.2 Atualização parcial (recolor sem reenviar geometria) — engine `plotly` (Tier 1)

Fallback quando não se usa PMTiles. Mesmo princípio: não reconstruir o mapa.

- A figura (geometria) é construída **uma vez por sessão**. Mudar o horizonte de previsão
  muta **apenas** `fig.data[0].z` do `FigureWidget` existente — o GeoJSON nunca é reenviado.
- A leitura/mutação do widget fica dentro de `reactive.isolate()` para não criar um loop
  auto-disparado (ler trait + mutar = loop infinito que trava o event loop — bug observado e
  corrigido).
- Custo medido do recolor: **~0,18 s** (escopo `alerts`) / ~3,7 s (`brasil`, 5573 polígonos).
- **É por isso que o mapa da HOME continua sendo um `FigureWidget`** (`alerts_map`) e não foi
  convertido para HTML estático: ele depende dessa mutação de `z` ao vivo.

### 1.3 Geometria pré-processada offline + DuckDB

- O trabalho pesado (reprojetar, **simplificar**, centróide) é feito **offline** pelo `mapconv`
  (tippecanoe). O painel só roda `SELECT ... ST_AsGeoJSON(geom)` num DuckDB read-only.
- Simplificação derruba o tamanho: detalhe cheio = 22 MB / 1,04 M vértices → ~1 km de
  tolerância = 3,5 MB. Knob opcional `SACS_MAP_SIMPLIFY_TOLERANCE`.

### 1.4 Cache / pré-aquecimento / sem rebuild periódico

- `_prewarm_geometry()` monta a FeatureCollection do escopo **no startup**, então a primeira
  requisição não paga o custo de build.
- Removido o `invalidate_later(30)` antigo que reconstruía o mapa inteiro a cada 30 s (e
  resetava o zoom do usuário). Auto-refresh agora é opt-in (`SACS_MAP_AUTOREFRESH_SECONDS`,
  default 0) — dado sintético é estático.

### 1.5 Escopo configurável

- `SACS_MAP_SCOPE` (`brasil` | `amazonia` | `alerts`) limita quantos polígonos são carregados
  no engine plotly (filtrado no SQL do DuckDB): `alerts` ≈ 12 polígonos, `amazonia` = 9 UFs,
  `brasil` = ~5573. (No engine maplibre todos viram tiles de qualquer forma.)

---

## 2. Gráficos Plotly (análise / explorar)

Esta é a otimização feita em 2026-06-08. O **mapa** já estava rápido; os **gráficos** não.

### 2.1 Diagnóstico: o gargalo NÃO era o dado

Os dados dos gráficos são minúsculos (12 meses de ciclo sazonal, previsão de 7 dias, grades
DLNM pequenas) e são **pré-computados** no `analysis.duckdb` — os charts só plotam tabelas
prontas, não calculam nada na hora. Logo, lentidão = **runtime de renderização**, não volume.

A causa: cada gráfico era um **`shinywidgets` `FigureWidget`** (ipywidgets/anywidget). Cada um
pagava a inicialização do runtime de widgets + a ponte (comm) bidirecional. Com ~9 gráficos
renderizando de uma vez ao abrir a aba Análise, isso vira uma rajada lenta.

### 2.2 Solução: renderizar Plotly como HTML estático via `render.ui`

Trocamos `@render_widget` (FigureWidget) por um wrapper `@_render_plotly` que devolve HTML
estático do Plotly por `@render.ui`. Sem a camada ipywidgets/anywidget.

```python
def _plotly_ui(fig: go.Figure) -> ui.Tag:
    div_id = "plt-" + uuid.uuid4().hex
    spec = fig.to_json()                      # {data, layout} embutido no HTML, sem comm
    # ... <div id=plt-…> + <script> que chama Plotly.newPlot(div, data, layout, config)

def _render_plotly(fn):                        # wrapper: mantém o corpo da função intacto
    @render.ui
    @functools.wraps(fn)
    def _wrapped():
        fig = fn()
        return _plotly_ui(fig) if fig is not None else None
    return _wrapped
```

O figure JSON vai **embutido na resposta HTML** (mesmo websocket, sem round-trip de widget) e
o `Plotly.newPlot` desenha direto. Menos peças = init mais rápido, especialmente a rajada de
vários charts.

### 2.3 A pegadinha: `plotly.js` + requirejs do Shiny

`plotly.to_html(include_plotlyjs="cdn")` **não** serve aqui: ele emite um `<script src>` puro
+ `Plotly.newPlot` global, que (a) corre risco de race em inserção dinâmica e (b) some sob o
requirejs que o Shiny carrega (caminho AMD).

O que foi **medido no navegador** (Chrome headless) no ambiente real do Shiny:

- `require`/`requirejs` existem (Shiny os carrega sempre).
- Mas `define.amd` é **falsy** → o UMD do plotly.js **não** se registra como módulo AMD; em vez
  disso ele cria o global **`window.Plotly`**.

Então a estratégia robusta:

1. No `<head>` (via `_app_header`), configurar o caminho do plotly no requirejs **uma vez**:
   `requirejs.config({paths:{plotly:'https://cdn.plot.ly/plotly-3.1.0.min'}})`.
2. Cada gráfico faz **poll do global** `window.Plotly`; se ainda não existe, dispara o load via
   `require(['plotly'], …)` (idempotente — o requirejs baixa 1× e cacheia) e re-tenta a cada
   150 ms; quando o global aparece, chama `Plotly.newPlot`.

Resultado: `plotly.js` é baixado **uma vez** (cacheado pelo navegador/CDN) e compartilhado por
todos os gráficos, sem AMD quebrado e sem race.

### 2.4 Config enxuto

`config = {"displayModeBar": False, "responsive": True}` — sem a toolbar (init um pouco mais
leve) e redesenho responsivo ao container.

### 2.5 Verificação

A conversão foi validada **com navegador headless** (Playwright + Chrome), não no escuro:

1. Mini-app isolado reproduzindo o ambiente Shiny (requirejs) → confirmou o mecanismo e
   revelou a pegadinha do `define.amd`.
2. App real local → 3 gráficos da aba Explorar renderizaram (3 `.js-plotly-plot`, 9 `main-svg`,
   0 erros JS).
3. **Site de produção** (`https://www.climasus.app.br/painel/`) após o deploy → idem.

---

## 3. Resumo das técnicas

| Alvo | Técnica | Efeito |
|---|---|---|
| Mapa | PMTiles + MapLibre (geometria no cliente) | geometria fora do websocket; só `{cod_ibge:cor}` trafega |
| Mapa | HTTP Range nos tiles | baixa só os tiles visíveis |
| Mapa | recolor parcial (`fig.data[0].z`) | nunca reenvia GeoJSON; ~0,18 s |
| Mapa | pré-processo offline (mapconv) + simplify | 22 MB → 3,5 MB; painel só faz SELECT |
| Mapa | pre-warm + sem rebuild periódico | primeira pintura sem custo de build; zoom não reseta |
| Gráficos | HTML estático (`render.ui`) em vez de `FigureWidget` | sem runtime ipywidgets por chart |
| Gráficos | `plotly.js` 1× via requirejs (global `window.Plotly`) | um download cacheado para todos os charts |
| Gráficos | dados pré-computados (`analysis.duckdb`) | charts plotam tabelas pequenas, não calculam |
| Gráficos | `displayModeBar:false`, `responsive:true` | init mais leve |
