# Plano de implementação — Mapa definitivo (Tier 2 + Tier 3)

**Data:** 2026-06-06 · **Engine de tiles:** mapconv gera o `.pmtiles` (D1) ·
**Coexiste com Tier 1 (Plotly)** via `SACS_MAP_ENGINE`.

> **STATUS (2026-06-06):** lado SACS **implementado e verificado** (Fases 1–4 + 7) com
> `SACS_MAP_ENGINE=maplibre`: tiles servidos com HTTP Range (206), mapa renderiza do PMTiles,
> recolor por previsão via `setFeatureState` (12/12 municípios, 0 erros). Default segue
> `plotly` até você flipar. Tile de verificação gerado localmente (Docker tippecanoe);
> substituível pelo do mapconv. Prod (Fase 6, GCS+CDN) pendente de implantação.

## Visão geral

```text
Offline (mapconv, 1x):   geom simplificado -> GeoJSON -> tippecanoe -> municipios.pmtiles  (LOD por zoom)
App (MapLibre GL JS):    pmtiles://.../municipios.pmtiles   (navegador busca só os tiles do viewport)
Cores dos alertas:       Shiny --send_custom_message--> JS setFeatureState({cod_ibge: cor})
Servir os tiles:         dev = rota estática do app (HTTP range) | prod = GCS bucket + Cloud CDN
```

A geometria nunca trafega pelo websocket; só tiles (cacheados pelo CDN/navegador) e um
payload minúsculo `{cod_ibge: cor}` por previsão → recolor instantâneo, pan/zoom carrega
tiles sob demanda.

Decisões: **D1** mapconv gera o pmtiles · **D2** coexistir com Plotly (`SACS_MAP_ENGINE`,
default `plotly` até validar) · **D3** MapLibre JS vendado em `www/vendor/` · **D4** Redis adiado.

---

## PARTE A — mapconv: o que produzir (contrato)

### A.1 Exportar GeoJSON do geom (já simplificado)

```sql
-- no duckdb do mapconv (com spatial), exportar só os atributos necessários
COPY (
  SELECT cast(cod_ibge AS VARCHAR) AS cod_ibge,  -- SEMPRE string, 7 dígitos
         nome, uf_sigla, cast(cod_uf AS VARCHAR) AS cod_uf, geom
  FROM municipios
) TO 'municipios.geojson' WITH (FORMAT GDAL, DRIVER 'GeoJSON');
```

### A.2 Gerar os vector tiles (tippecanoe)

```bash
tippecanoe \
  -o municipios.pmtiles \
  -l municipios \                 # NOME DA CAMADA (o app espera exatamente "municipios")
  -n "Municipios BR" \
  --minimum-zoom=3 \              # 3 = visão nacional
  --maximum-zoom=10 \             # 10 = detalhe municipal (suba p/ 11-12 se quiser mais)
  --coalesce-densest-as-needed \  # LOD: funde polígonos densos em zoom baixo
  --detect-shared-borders \       # simplifica bordas compartilhadas (evita micro-vãos)
  --simplification=10 \
  -y cod_ibge -y nome -y uf_sigla -y cod_uf \  # mantém só esses atributos (tiles menores)
  --force \
  municipios.geojson
```

### A.3 Contrato que o app espera (NÃO mudar sem avisar)

| | Valor |
|---|---|
| Arquivo | `municipios.pmtiles` (PMTiles v3) |
| Camada (`source-layer`) | **`municipios`** |
| Chave de join | **`cod_ibge`** — VARCHAR de 7 dígitos (sem `.0`, com zeros à esquerda) |
| Atributos | `cod_ibge`, `nome`, `uf_sigla`, `cod_uf` |
| CRS | EPSG:4326 | 
| Zooms | 3–10 |

### A.4 Validar e entregar

```bash
pmtiles show municipios.pmtiles      # confere header, zooms, camada, contagem
```
Entregar em `painel_synth/data/tiles/municipios.pmtiles` (subpasta dedicada — só ela é
exposta via HTTP) **ou** subir no GCS e me passar a URL (`SACS_PMTILES_URL`).

> Quando tiver níveis `uf`/`regioes`, dá pra gerar como camadas extras (ou pmtiles
> separados) para um modo "nacional por UF → municípios ao aproximar" (Fase 5, opcional).

---

## PARTE B — app SACS: o que eu implemento

### Fase 1 — Config + engine switch
- `config.py`: `map_engine` (`plotly`|`maplibre`, default `plotly`), `pmtiles_url`
  (dev: `geo/municipios.pmtiles`; prod: URL do CDN), `map_basemap` (`none`|`carto-positron`).
- env: `SACS_MAP_ENGINE`, `SACS_PMTILES_URL`, `SACS_MAP_BASEMAP`.

### Fase 2 — Servir o pmtiles em dev (HTTP range)
- `App(..., static_assets={"/geo": PROJECT_ROOT/"data", "/static": PANEL_DIR/"www"})`
  (Starlette StaticFiles → suporta `Range`, necessário p/ PMTiles). Validar range no dev.
- Fallback claro se o arquivo não existir (mensagem no mapa + log).

### Fase 3 — Componente MapLibre (JS vendado)
- Vendar em `www/vendor/`: `maplibre-gl.js`, `maplibre-gl.css`, `pmtiles.js`.
- `www/sacs_map.js`:
  - registra o protocolo `pmtiles`;
  - cria o mapa (basemap conforme config: fundo claro offline, ou raster carto se online);
  - `addSource('munis', {type:'vector', url:'pmtiles://'+URL, promoteId:{municipios:'cod_ibge'}})`;
  - `addLayer({id:'munis-fill', type:'fill', source:'munis', 'source-layer':'municipios',
     paint:{'fill-color':['coalesce',['feature-state','color'], NO_ALERT_HEX], 'fill-opacity':0.85}}})`
     + uma layer de borda fina branca;
  - hover → popup (nome/uf via `queryRenderedFeatures`);
  - `on('load')` → `Shiny.setInputValue('map_ready', Date.now())` (handshake);
  - `Shiny.addCustomMessageHandler('sacs-map-colors', msg => {...})` aplica `setFeatureState`
    (limpando os ids do payload anterior).
- UI (quando `engine=maplibre`): `ui.tags.div(id="sacs-maplibre", class_="map-shell home-map")`
  + include do JS/CSS vendados.

### Fase 4 — Ponte de coloração (recolor por previsão)
- server `@reactive.effect` (async): depende de `input.map_ready()` + `snapshot_records()`;
  monta `{cod_ibge: hex}` dos municípios em alerta e
  `await session.send_custom_message("sacs-map-colors", {"colors": payload})`.
- Helper puro testável: `_alert_color_payload(records) -> dict[str,str]` (alerta→hex).
- Home server escolhe o output conforme `SACS_MAP_ENGINE` (plotly = output_widget atual;
  maplibre = a div + a ponte). KPIs/legenda/previsão continuam iguais.

### Fase 5 — (opcional) clique e níveis
- Clique no município → `Shiny.setInputValue('map_clicked_code', code)` → seleciona na
  página Municípios (unifica com a tabela).
- Modo progressivo UF→município (precisa das camadas `uf` nos tiles).

### Fase 6 — Prod (GCS + Cloud CDN) = Tier 3
- Subir `municipios.pmtiles` num bucket GCS; **Cloud CDN** na frente.
- Bucket: **CORS** liberado p/ o domínio do painel, **range requests** (GCS suporta),
  `Cache-Control: public, max-age=31536000, immutable` (versionar no nome do arquivo).
- `SACS_PMTILES_URL=https://<cdn>/municipios.pmtiles`. Atualizar `docs/deploy-gcp-vm.md`.

### Fase 7 — Verificar + testes
- Playwright (engine=maplibre): carga inicial (só tiles do viewport → rápido), recolor por
  previsão (setFeatureState ~instantâneo), pan/zoom carrega tiles, hover/clique. Timing vs Plotly.
- Testes unitários: config (engine/url), `_alert_color_payload`, rota estática existe.
  (O JS é coberto por e2e Playwright, não por unit.)
- `pytest` + `ruff` verdes.

---

## PARTE C — coexistência, fallback, riscos

- **Coexiste com Tier 1**: nada é removido; `SACS_MAP_ENGINE` alterna. Default `plotly` até o
  MapLibre estar validado; aí você flipa pra `maplibre` e compara fluidez.
- **Fallback**: se `engine=maplibre` mas o `.pmtiles` não existe/360 → mensagem clara (e opção
  de cair pra Plotly).
- **Riscos**: (1) HTTP range no static do Shiny — validar; (2) versão MapLibre × plugin pmtiles
  — fixar versões vendadas; (3) basemap offline (fundo) vs online (raster carto); (4) `cod_ibge`
  precisa ser **string** nos tiles (senão o join/feature-state falha — vão -tile em branco);
  (5) CORS/range no GCS em prod.
- **Sub-decisões durante a implementação**: basemap (offline/online), zoom máximo dos tiles,
  clique-seleção agora ou depois.

## Ordem sugerida de execução

1. (Você) mapconv → `municipios.pmtiles` conforme PARTE A.
2. (Eu) Fases 1–2 (config + servir) — posso adiantar mesmo sem o arquivo (com fallback).
3. (Eu) Fases 3–4 (MapLibre + recolor) — valido de verdade quando o `.pmtiles` chegar.
4. (Eu) Fase 7 (verificação A/B vs Plotly).
5. (Nós) Fase 6 (prod GCS+CDN) quando for implantar.
