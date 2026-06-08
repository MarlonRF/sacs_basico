# Deploy do painel na GCP — Compute Engine (VM)

O painel roda em container, via `docker compose`, numa VM do Compute Engine. Espelha o
desenho das 5 VMs do projeto: o mesmo `infra/compose/Dockerfile` serve todos os serviços.

## 1. Rodar localmente (como agora, sem Docker)

```powershell
cd painel_synth
.venv\Scripts\Activate.ps1
shiny run apps/panel/app.py --port 8050
# abre em http://127.0.0.1:8050
```

A geometria vem de `data/painel_geo.duckdb`; o escopo padrão do mapa é `brasil`
(todos os ~5573 municípios). Para um mapa mais leve:

```powershell
$env:SACS_MAP_SCOPE = "amazonia"   # ou "alerts" (só municípios com alerta)
shiny run apps/panel/app.py --port 8050
```

## 2. Build da imagem (panel-only, enxuta)

```bash
cd painel_synth
docker build -f infra/compose/Dockerfile --build-arg EXTRAS=panel -t sacs-panel:latest .
```

`EXTRAS=panel` instala só o necessário para o painel (shiny, plotly, pyarrow, shapely,
duckdb). Omita o `--build-arg` (default `all`) se quiser a imagem compartilhada com os
demais serviços. O build pré-instala a extensão `spatial` do DuckDB — em VM sem internet,
garanta que o **build** tenha rede.

## 3. Subir na VM com docker compose

Na VM (Debian/Ubuntu com Docker + Compose plugin):

```bash
git clone <repo> && cd sacs/painel_synth
cp .env.example .env            # ajuste se necessário
docker compose -f infra/compose/docker-compose.yml up -d --build seed panel
```

- `seed` semeia o SQLite no volume `runtime_data` e encerra.
- `panel` sobe o Shiny em `0.0.0.0:8050` (já configurado no compose).
- A geometria (`painel_geo.duckdb`) vem dentro da imagem; o SQLite fica no volume.

Para expor publicamente com HTTPS, use o serviço `caddy` do compose (porta 8080) ou um
load balancer da GCP.

## 4. Rede / firewall

```bash
# regra de firewall liberando a porta do painel para seu IP
gcloud compute firewall-rules create sacs-panel \
  --allow tcp:8050 --source-ranges <SEU_IP>/32 --target-tags sacs-panel
# a VM precisa da tag de rede "sacs-panel"
```

Prefira **não** expor 8050 direto na internet: coloque o Caddy/HTTPS na frente, ou acesse
via IAP/túnel `gcloud compute ssh --tunnel-through-iap`.

## 5. Variáveis de ambiente úteis

| Var | Default | Para quê |
|---|---|---|
| `SACS_MAP_ENGINE` | `plotly` | `plotly` (Tier 1) \| `maplibre` (Tier 2/3, PMTiles) |
| `SACS_MAP_SCOPE` | `brasil` | `brasil` \| `amazonia` \| `alerts` (engine plotly) |
| `SACS_MAP_STYLE` | `carto-positron` | engine plotly; `white-bg` se a VM não tiver internet |
| `SACS_MAP_BASEMAP` | `carto-positron` | engine maplibre; `none` para VM sem internet |
| `SACS_PMTILES_URL` | `geo/municipios.pmtiles` | engine maplibre; em prod, a URL do GCS+CDN |
| `SACS_MAP_AUTOREFRESH_SECONDS` | `0` | >0 liga refresh periódico (para dados reais) |
| `SACS_PANEL_HOST` / `SACS_PANEL_PORT` | `0.0.0.0` / `8050` | bind do servidor |
| `SACS_GEO_DUCKDB` | `data/painel_geo.duckdb` | caminho alternativo do DuckDB de geometrias |

## 6. Engine maplibre (Tier 2/3) — vector tiles via GCS + Cloud CDN

O engine `maplibre` renderiza os polígonos a partir de um **PMTiles** (vector tiles) no
navegador; a geometria nunca passa pelo websocket. Em dev o `.pmtiles` é servido pelo próprio
app em `/geo` (a partir de `data/tiles/`). Em produção, sirva-o de um **bucket GCS + Cloud CDN**:

```bash
# 1) subir o tile (gerado pelo mapconv) no bucket
gsutil cp municipios.pmtiles gs://<bucket>/municipios.pmtiles
# 2) cache longo + imutável (versionar no nome ao atualizar)
gsutil setmeta -h "Cache-Control: public, max-age=31536000, immutable" gs://<bucket>/municipios.pmtiles
# 3) CORS liberado para o domínio do painel (PMTiles faz fetch + Range cross-origin)
#    cors.json: [{"origin":["https://painel.example.org"],"method":["GET","HEAD"],
#                 "responseHeader":["Range","Content-Range","Content-Length"],"maxAgeSeconds":3600}]
gsutil cors set cors.json gs://<bucket>
```

Depois aponte o painel para o CDN e ative o engine:

```bash
SACS_MAP_ENGINE=maplibre
SACS_PMTILES_URL=https://<cdn-host>/municipios.pmtiles
```

GCS suporta HTTP Range nativamente (requisito do PMTiles). Com o tile no CDN, a geometria
é cacheada pelo CDN/navegador e o app só envia o payload `{cod_ibge: cor}` por previsão.

## 7. Checklist de fumaça na VM

```bash
docker compose -f infra/compose/docker-compose.yml ps          # panel "running"
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8050/  # 200
docker compose -f infra/compose/docker-compose.yml logs panel | tail
```
