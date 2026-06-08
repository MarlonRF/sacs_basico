---
title: "Mapa — municípios como POLÍGONOS (choropleth) a partir de data/municipios.parquet"
executor: "Codex"
status: "proposto"
---

# Mapa — municípios (polígonos) a partir do GeoParquet

**Correção de rumo:** a versão anterior desenhava **pontos** (centroides). O usuário quer os **contornos
(polígonos)** dos municípios — e o `mapconv` já entrega os polígonos simplificados prontos no parquet.
Esta versão renderiza **choropleth de polígonos**, não pontos.

## Evidência (schema real do parquet — não inventar)

`data/municipios.parquet` (17 MB), **5.573 feições** (Brasil inteiro), inspecionado em 2026-06-05:

- Colunas: `nivel`, `cod_ibge`, `cod_datasus`, `nome`, `uf_sigla`, `cod_uf`, `cod_rgint`,
  `centroid_lon`, `centroid_lat`, `ponto_rep_lon`, `ponto_rep_lat`, `area_km2`, `bbox_*`, `n_vertices`, **`geometry`**.
- `geometry` = **WKB de polígonos/multipolígonos**, **EPSG:4326**, já simplificado (~3 KB/feição em média, máx 53 KB).
- Há **centroides já calculados** (`centroid_lon/lat`, `ponto_rep_lon/lat`) — não recalcular com shapely.

## O que implementar

0. **Ambiente:** garantir `pyarrow` e `shapely` instalados no extra `panel` do `pyproject.toml`
   (`pip install -e ".[panel]"`). Hoje faltam no `.venv` → é parte do motivo do painel não abrir o mapa.

1. **`src/sacs_core/geo/loader.py`** → nova função `load_municipality_polygons()`:
   - Ler o parquet com pyarrow. Mapear colunas pelos nomes **reais** acima (o `_column()` com fallback
     `cod_ibge`/`nome`/`uf_sigla`/`cod_uf`/`cod_rgint` já cobre — manter).
   - Converter `geometry` (WKB) → geometria GeoJSON via `shapely.from_wkb(wkb).__geo_interface__`
     (ou `shapely.geometry.mapping`). **Manter o polígono** (Polygon/MultiPolygon), não reduzir a ponto.
   - Devolver `FeatureCollection` de polígonos. Props normalizadas: `municipality_code = str(cod_ibge).zfill(7)`,
     `municipality_name = nome`, `uf = uf_sigla`, `state_code = str(cod_uf).zfill(2)`. `lru_cache(maxsize=1)`.
   - Caminho via `SACS_MUNICIPIOS_PARQUET` (default `data/municipios.parquet`) — já existe.
   - **Manter** `load_municipality_points()` como helper leve opcional, mas reescrevê-lo para usar as colunas
     `ponto_rep_lon/lat` **já prontas** (sem `shapely`, sem recalcular centroide). Não é a camada principal.

2. **`src/sacs_core/geo/choropleth.py`** → adicionar `severity_ranks(alerts, geometries)` que devolve
   `(locations, z)` **na mesma ordem** das feições: `locations = [municipality_code...]`,
   `z = [rank...]` com `rank` = `0` (sem alerta) ou `1..5` por severidade
   (`green=1, yellow=2, orange=3, red=4, extreme=5`). Reusar `_aggregate_to_municipality`.
   `SEVERITY_HEX`/`NO_ALERT_HEX` continuam **fonte única** de cor.

3. **`apps/panel/app.py`** (aba Mapa) → trocar `Scattermapbox` (pontos) por **`go.Choroplethmapbox`**:
   - `geojson = load_municipality_polygons()` (enviado **1×**, cacheado), `featureidkey="properties.municipality_code"`.
   - `locations`, `z` vindos de `geo.severity_ranks(...)`. `zmin=0`, `zmax=5`.
   - `colorscale` **discreta** (6 degraus) mapeando rank→cor: `0→NO_ALERT_HEX`, `1..5→SEVERITY_HEX`
     (verde/amarelo/laranja/vermelho/extremo). `marker_line_width≈0.3` p/ contornos, `marker_line_color="#FFFFFF"`,
     `showscale=False` (legenda de severidade própria, opcional).
   - **Atualização só-cor:** `go.FigureWidget`; no update mudar **apenas** `widget.data[0].z`
     (geojson/locations ficam fixos). Sem reenviar geometria.
   - Layout: `mapbox_style="carto-positron"`, centro Brasil (`lon=-55, lat=-12`), `zoom≈3.2`, `margin=0`, tela cheia.
   - Hover: nome / UF / severidade.
   - **Remover** o branch de markers/pontos da aba (funções `_municipality_marker_style` etc.).

4. **Aposentar resíduos:** não há `build.py`/TopoJSON mais (já removido); confirmar que `geo/assets` não tem
   `.geojson` órfão referenciado. Nada de `geobr`.

5. **Commitar `data/municipios.parquet`** (só `data/runtime/` é ignorado) para o painel "receber" o dado em
   qualquer ambiente.

6. **Estados (gancho, não agora):** quando chegar o parquet de UF, `load_states()` (27 polígonos, leve) como
   camada-base/contorno por cima. Não bloqueia esta entrega.

## Tradeoff (assumido, decidido)

5.573 polígonos no plotly `Choroplethmapbox` carregam em alguns segundos no localhost — aceitável para protótipo,
e é o que o `mapconv` foi feito para entregar. **Escala real = mapa fase 2** (vector tiles `.pmtiles` + maplibre),
já no roadmap (`README.md`). Não otimizar agora além do só-cor.

**Pronto quando:** a aba Mapa abre mostrando os **contornos dos 5.573 municípios** do Brasil, preenchidos por
severidade (cinza onde não há alerta), em tela cheia, com atualização só-cor; sem erro de `shapely`/arquivo faltando.
Testes depois.
