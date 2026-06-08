# Decisions

- The first UI is Shiny for Python.
- The first data source is deterministic synthetic data.
- The first functional database is SQLite for local speed.
- Docker Compose simulates the 5 VM topology.
- `climasus-etl-dagster` is the reference for Dagster structure; `climasus-etl` legacy is not reused.
- Postgres/MinIO/MLflow are included in Compose now, but only MLflow uses Postgres in this first cut.

## Geometry backend & canonical schema (2026-06-05, S1.2)

- **Map geometry source is DuckDB** (`data/painel_geo.duckdb`, table `municipios`),
  read in `read_only` mode with the `spatial` extension. It proved more efficient than
  reading the GeoParquet at runtime: the heavy work (reproject, simplify, centroid) is
  done offline by `mapconv`; the panel only runs `SELECT ... ST_AsGeoJSON(geom)`.
  See `guia-geoparquet-duckdb-plotly.md`.
- **Canonical column schema** (DuckDB and parquet): `cod_ibge` (7-digit VARCHAR, join key),
  `nome`, `uf_sigla`, `cod_uf`, `cod_rgint`, `geom`. Aligned with `mapconv` output.
  Rationale: a single contracted schema removes the previous silent `CD_MUN`/`cod_ibge`
  dualidade in `geo/loader.py` that could drop geometries without error.
- **Backend selection** (`geo/loader.py`): auto — DuckDB when `data/painel_geo.duckdb`
  exists, else the parquet fallback. Force with `SACS_GEO_BACKEND=duckdb|parquet`.
  DuckDB path overridable via `SACS_GEO_DUCKDB` / `SACS_GEO_DUCKDB_TABLE`.
- **Legacy parquet schema** (original IBGE shapefiles: `CD_MUN`, `NM_MUN`, `SIGLA_UF`,
  `CD_UF`) is accepted only via `SACS_GEO_LEGACY_SCHEMA=1`; otherwise the loader raises a
  `ValueError` naming the missing canonical column instead of failing silently.
- **Renderer:** keep Plotly's MapLibre choropleth (`go.Choroplethmap` / `px.choropleth_map`),
  never the d3 renderer — d3 inverts ring winding and paints the polygon complement.

## Panel performance & deploy (2026-06-06)

- **Renderer:** stay on Plotly `go.Choroplethmap` (MapLibre) via shinywidgets — not Folium.
  Optimised rather than replaced.
- **No periodic full rebuild:** the old `invalidate_later(30)` rebuilt the whole 5573-polygon
  map (and every tab) every 30s, resetting the user's zoom/pan. Removed. Auto-refresh is now
  opt-in via `SACS_MAP_AUTOREFRESH_SECONDS` (default 0); synthetic data is static.
- **Map scope is configurable** (`SACS_MAP_SCOPE`, default `brasil`): only the municipalities
  in scope are loaded (filtered in DuckDB SQL) and sent to the browser — `alerts` draws ~12
  polygons, `amazonia` = 9 Legal Amazon states, `brasil` = all ~5573 (the default; see the
  later "Panel layout v2" block). Note this `map_scope` only applies to the Plotly engine; the
  maplibre engine always serves every municipality as vector tiles.
- **Basemap:** `SACS_MAP_STYLE` default `carto-positron` (needs internet); use `white-bg` for
  air-gapped VMs. Center/zoom are computed from the drawn features' bounding box.
- **Removed dead code:** `geo.choropleth_features`, `geo.aggregate_to_state` and the
  municipality *points* loaders were unused by the panel. The panel uses polygons +
  `severity_ranks` only.
- **Deploy target:** Google Cloud **Compute Engine VM** running the container via
  `docker compose` (mirrors the 5-VM design). The image pre-installs the DuckDB `spatial`
  extension at build time. See `docs/deploy-gcp-vm.md`.

## Panel layout v2 (2026-06-06, from wireframe)

- **Three pages** via top navbar: **Home** (map left + summary/legend right),
  **Municipios** (clickable municipality table — clicking a row selects it — + time series
  of the selected municipality) and **Avaliacao** (HHWS metric cards + contingency table +
  reserved DLNM area).
- **Default map scope is `brasil`** (all ~5573 shapes) so fluidity can be evaluated with the
  full set; switch to `amazonia`/`alerts` for a lighter map. The 5573-polygon Plotly map
  takes ~10s to first paint — a known cost of plotting every shape via MapLibre.
- **Forecast horizon (1–7 days)** on Home maps onto a daily alert snapshot (anchor = first
  date); the map + summary update with the horizon. Placeholder semantics until real
  forecast data exists.
- **Contingency matrix** is rendered as an HTML table (`render.ui`), not `render.table`,
  to avoid a hard `jinja2` dependency (`render.table` imports `pandas.io.formats.style`).
- **DLNM charts** (risk / 2D surface): space reserved on Avaliacao; code + data to be
  integrated later.
- **Floating footer** on every page: supporter logos (Ministerio da Saude, Fiocruz, INPE —
  text placeholders for now, swap for `<img src="logos/...">`) + "Sobre" / "Outros
  parceiros" links (hrefs TBD).

## Map performance — Tier 1 (2026-06-06)

- **Partial map updates:** the map figure (geometry) is built once per session; changing the
  forecast horizon mutates only `fig.data[0].z` on the existing FigureWidget — the GeoJSON is
  never re-sent. The widget read/mutation inside the effect is wrapped in `reactive.isolate()`
  to avoid a self-triggering loop (reading widget traits + mutating them = infinite loop that
  blocks the event loop and kills the websocket — observed and fixed).
  Measured recolor: ~0.18s (alerts scope) / ~3.7s (brasil, 5573 polys — MapLibre repaint).
- **Cache pre-warm:** `_prewarm_geometry()` builds the scoped FeatureCollection at startup so
  the first request doesn't pay the build cost.
- **Optional simplification:** `SACS_MAP_SIMPLIFY_TOLERANCE` (default 0 = off). The shipped
  `painel_geo.duckdb` is expected to carry already-simplified geometry; the knob exists for
  full-detail sources. Measured: full detail = 22 MB / 1.04 M vertices; ~1 km simplify → 3.5 MB.
- **Geometry drop-in contract:** a new simplified `painel_geo.duckdb` drops in with no code
  change as long as it keeps table `municipios` + canonical columns (`cod_ibge` 7-digit
  VARCHAR, `nome`, `uf_sigla`, `cod_uf`, `cod_rgint`, `geom`). Point elsewhere via
  `SACS_GEO_DUCKDB` / `SACS_GEO_DUCKDB_TABLE`.

## Map engine: MapLibre + PMTiles (Tier 2/3, 2026-06-06)

- **Two engines via `SACS_MAP_ENGINE`** (`plotly` default | `maplibre`). Plotly stays as the
  Tier 1 fallback; maplibre is the scalable Tier 2/3 path. Both coexist — flip the env to A/B.
- **maplibre engine:** geometry is served as **PMTiles vector tiles** and rendered by MapLibre
  GL JS in the browser (vendored in `apps/panel/www/vendor/`, maplibre-gl 4.7.1 + pmtiles
  3.2.1). The server NEVER builds the FeatureCollection; only a tiny `{cod_ibge: hex}` payload
  crosses the websocket per snapshot, applied via `setFeatureState`. Pan/zoom loads only the
  visible tiles (LOD baked by zoom).
- **Serving:** dev = `App(static_assets={"/geo": data/tiles})` (Starlette StaticFiles, HTTP
  Range / 206 — verified, required by PMTiles). Only `data/tiles/` is exposed, never the
  duckdb/sqlite. Prod = `SACS_PMTILES_URL` → GCS bucket + Cloud CDN.
- **Shiny↔JS bridge:** server→client `session.send_custom_message("sacs-map-colors", ...)`
  from an async `@reactive.effect` gated on `input.map_ready()`; client→server
  `Shiny.setInputValue(..., {priority:'event'})`. The map signals readiness by retrying until
  `Shiny.setInputValue` is bound (it appears only after Shiny connects; the map 'load' can
  fire earlier — verified gotcha).
- **Tiles contract:** PMTiles with source-layer `municipios`, `cod_ibge` as a 7-digit STRING
  (feature-state id via `promoteId`), zooms 3–10, EPSG:4326. Generated by `mapconv`
  (tippecanoe); a verification copy was generated locally (Docker tippecanoe v2.53.0).
