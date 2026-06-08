# Handoff — Deploy SACS-Amazônia no GCP (estado em 08/06/2026)

## Situação atual

O painel está **rodando em produção com HTTPS** em:

```
https://climasus.app.br/painel/        (e https://www.climasus.app.br/painel/)
```

HTTP 200, certificado **Let's Encrypt válido** para `climasus.app.br` e `www.climasus.app.br`.
O HTTP puro (porta 80) **redireciona automaticamente** para HTTPS (308). Sem OOM, sem rebuild.
A barra final em `/painel/` é obrigatória.

**IP estático.** O IP externo foi promovido a estático (`sacs-panel-ip` = `34.122.129.34`,
região `us-central1`), então **não muda mais** ao parar/ligar a VM. Para conferir:

```bash
gcloud compute addresses describe sacs-panel-ip --region us-central1 \
  --format "value(address,status)"
```

> **A barra final em `/painel/` é obrigatória.** O Shiny emite URLs de assets *relativas*
> (`lib/…`, `assets/…`, `geo/…`, `websocket/`). Sem a barra final o navegador resolve esses
> assets na raiz do domínio, onde caem no `respond` catch-all do Caddy (texto puro) — e a
> página renderiza como HTML cru, sem CSS/JS. O Caddyfile já redireciona `/painel` → `/painel/`
> (308) para garantir isso (ver "Problemas que JÁ foram resolvidos").

---

## Infraestrutura GCP

| Item | Valor |
|------|-------|
| Instância | `instance-20260607-205434` |
| Zona | `us-central1-c` |
| Tipo | `e2-micro` (free tier) — 1 vCPU, 969 MiB RAM |
| IP externo | `34.122.129.34` (**estático**, reservado como `sacs-panel-ip`) |
| Domínio / HTTPS | `climasus.app.br` + `www` — cert Let's Encrypt automático via Caddy |
| Tuning de RAM | swap 1 GB (`/swapfile`, `swappiness=10`) + Google Ops Agent **desativado** |
| Disco | **20 GB** pd-balanced (crescido de 10 GB para caber a imagem `all`; ver tabela de problemas) |
| Usuário SSH (gcloud) | `Readone` (com sudo) |
| Home do app | `/home/marlonresendefaria/painel_synth` |
| SO | Debian/Ubuntu Linux |

**Atenção e2-micro:** RAM apertada (~773 MiB usada em idle). Não subir mlflow/postgres/minio junto com panel — OOM garantido.

---

## Containers em execução

```
compose-caddy-1   caddy:2.8-alpine    Up    0.0.0.0:80→80, 0.0.0.0:443→443
compose-panel-1   sacs-panel:latest   Up    0.0.0.0:8050→8050
compose-seed-1    sacs-panel:latest   Exited (0)   ← executa uma vez e termina
```

Comandos para verificar estado:

```bash
gcloud compute ssh instance-20260607-205434 --zone us-central1-c \
  --command "cd /home/marlonresendefaria/painel_synth && sudo docker compose -f infra/compose/docker-compose.yml ps"
```

---

## Arquitetura de dados

```
GCS Bucket (público HTTPS)
  └── https://storage.googleapis.com/climasus/analysis.duckdb
        └── Banco analítico v2 (tabelas pré-computadas: municipalities, alerts, dlnm, hhws...)

VM GCP
  └── seed: gera 540 alertas sintéticos → /app/data/runtime/sacs.sqlite
  └── panel: lê sacs.sqlite (dados operacionais) + analysis.duckdb (análise) via DuckDB httpfs
```

A variável de ambiente `SACS_ANALYSIS_DUCKDB_URL` controla qual banco analítico usar. Está configurada diretamente no `docker-compose.yml` (não precisa de `.env` na VM).

---

## Arquivos modificados no repositório local (`painel_synth/`)

### 1. `src/sacs_core/analysis/store.py`

Adicionado suporte a banco DuckDB remoto via HTTPS (DuckDB httpfs). Trecho chave:

```python
def get_v2_duckdb_url() -> str | None:
    return os.environ.get("SACS_ANALYSIS_DUCKDB_URL")

@lru_cache(maxsize=1)
def has_v2() -> bool:
    if get_v2_duckdb_url():
        return True
    return v2_manifest_path().exists() and v2_duckdb_path().exists()

def _query_df(sql: str, params: tuple[Any, ...] = ()) -> pd.DataFrame:
    url = get_v2_duckdb_url()
    if url:
        with duckdb.connect(":memory:") as con:
            con.execute("INSTALL httpfs; LOAD httpfs;")
            con.execute(f"ATTACH '{url}' AS analysis_db (READ_ONLY);")
            con.execute("USE analysis_db;")
            return con.execute(sql, params).fetchdf()
    else:
        with duckdb.connect(str(v2_duckdb_path()), read_only=True) as con:
            return con.execute(sql, params).fetchdf()
```

### 2. `infra/compose/Dockerfile`

Pré-instala extensões DuckDB em build time (evita download na VM sem internet):

```dockerfile
FROM python:3.12-slim
ARG EXTRAS=all
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY apps ./apps
COPY services ./services
COPY orchestration ./orchestration
COPY data ./data
RUN pip install --upgrade pip && pip install -e ".[${EXTRAS}]"
RUN python -c "import duckdb; c=duckdb.connect(); c.execute('INSTALL spatial; INSTALL httpfs'); c.close(); print('extensions pre-installed')" \
    || echo "duckdb absent or offline; extensions will be installed at runtime"
EXPOSE 8000 8050 3000
```

### 3. `infra/compose/docker-compose.yml`

Mudanças principais:
- Todos os serviços com `image: sacs-panel:latest` (build comentado) — **nunca rebuilda na VM**
- `SACS_ANALYSIS_DUCKDB_URL` adicionado ao anchor `&sacs_env` (todos os serviços herdam)
- `dagster` e `training` colocados em `profiles:` para não subir por default
- Portas do caddy: `${CADDY_HTTP_PORT:-8080}:80` (override via `.env` na VM)

Arquivo completo:

```yaml
services:
  seed:
    image: sacs-panel:latest
    environment: &sacs_env
      SACS_ENV: compose
      SACS_DATABASE_URL: sqlite:////app/data/runtime/sacs.sqlite
      SACS_SYNTHETIC_SEED: 20260604
      SACS_SYNTHETIC_DAYS: 45
      SACS_SYNTHETIC_MUNICIPALITIES: 12
      SACS_PANEL_HOST: 0.0.0.0
      SACS_MAP_SCOPE: brasil
      SACS_MAP_STYLE: carto-positron
      SACS_MAP_ENGINE: maplibre
      SACS_PMTILES_URL: geo/municipios.pmtiles
      SACS_MAP_BASEMAP: carto-positron
      MLFLOW_TRACKING_URI: http://mlflow:5000
      MLFLOW_S3_ENDPOINT_URL: http://minio:9000
      AWS_ACCESS_KEY_ID: minio
      AWS_SECRET_ACCESS_KEY: minio123
      AWS_DEFAULT_REGION: us-east-1
      SACS_ANALYSIS_DUCKDB_URL: "${SACS_ANALYSIS_DUCKDB_URL:-https://storage.googleapis.com/climasus/analysis.duckdb}"
    volumes:
      - runtime_data:/app/data/runtime
      - model_artifacts:/app/artifacts
    command: ["sacs-seed-synthetic"]

  inference:
    image: sacs-panel:latest
    restart: unless-stopped
    depends_on:
      seed:
        condition: service_completed_successfully
    environment: *sacs_env
    ports:
      - "8000:8000"
    volumes:
      - runtime_data:/app/data/runtime
      - model_artifacts:/app/artifacts
    command: ["uvicorn", "services.inference.main:app", "--host", "0.0.0.0", "--port", "8000"]

  panel:
    image: sacs-panel:latest
    restart: unless-stopped
    depends_on:
      seed:
        condition: service_completed_successfully
    environment: *sacs_env
    ports:
      - "8050:8050"
    volumes:
      - runtime_data:/app/data/runtime
    command: ["shiny", "run", "apps/panel/app.py", "--host", "0.0.0.0", "--port", "8050"]

  caddy:
    image: caddy:2.8-alpine
    restart: unless-stopped
    depends_on:
      - panel
    environment:
      SACS_HOST: "${SACS_HOST:-:80}"
    ports:
      - "${CADDY_HTTP_PORT:-8080}:80"
      - "${CADDY_HTTPS_PORT:-8443}:443"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro

volumes:
  postgres_data:
  minio_data:
  runtime_data:
  model_artifacts:
```

### 4. `.dockerignore`

Exclui arquivos pesados do build context para manter a imagem em ~834 MB:

```
.venv/
__pycache__/
*.py[cod]
.pytest_cache/
.ruff_cache/
.mypy_cache/
.git/
.env
data/runtime/
data/analysis/
data/*.duckdb
data/*.sqlite
data/*.db
artifacts/
mlruns/
*.sqlite *.sqlite-wal *.sqlite-shm *.db *.duckdb *.duckdb.wal *.duckdb.wal.1 *.duckdb.tmp
.DS_Store
panel.tar
```

### 5. `.env.example` e `.env` local

Variável adicionada:

```env
SACS_ANALYSIS_DUCKDB_URL=https://storage.googleapis.com/climasus/analysis.duckdb
```

---

## Fluxo de atualização (quando mudar código)

**Tudo no Windows local**, depois envia pra VM:

```powershell
# 1. Build local (~/3 min)
cd C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth
docker build -f infra/compose/Dockerfile --build-arg EXTRAS=all -t sacs-panel:latest .

# 2. Salvar tar (~816 MB)
docker save sacs-panel:latest -o panel.tar

# 3. Enviar tar (usar sempre caminho absoluto — pscp.exe não expande ~)
gcloud compute scp C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\panel.tar `
  instance-20260607-205434:/tmp/panel.tar --zone us-central1-c

# 4. Enviar compose atualizado (se mudou)
gcloud compute scp C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\infra\compose\docker-compose.yml `
  instance-20260607-205434:/tmp/docker-compose.yml --zone us-central1-c

# 5. Na VM: carregar imagem e mover compose
gcloud compute ssh instance-20260607-205434 --zone us-central1-c --command "
  sudo mv /tmp/docker-compose.yml /home/marlonresendefaria/painel_synth/infra/compose/docker-compose.yml
  sudo chown marlonresendefaria:marlonresendefaria /home/marlonresendefaria/painel_synth/infra/compose/docker-compose.yml
  cd /home/marlonresendefaria/painel_synth
  sudo docker compose -f infra/compose/docker-compose.yml down --remove-orphans
  sudo docker load -i /tmp/panel.tar
  sudo docker compose -f infra/compose/docker-compose.yml up -d caddy panel
"
```

> **NUNCA use `--build` no `docker compose up` na VM** — a e2-micro tem 1 GB RAM e OOM-killa o build.

---

## Problemas que JÁ foram resolvidos (não repetir)

| Problema | Causa | Solução |
|---|---|---|
| `pscp: unable to open .../docker-compose.yml: permission denied` | `pscp.exe` não consegue escrever direto no home de outro user | Sempre enviar para `/tmp/` e mover com `sudo mv` |
| `pscp: No such file or directory` para paths relativos | `pscp.exe` não expande paths relativos bem | Usar **caminho absoluto** no source: `C:\Users\Readone\...` |
| `pscp --recurse` quebrando com `~/` | Bug do wrapper `pscp.exe` do gcloud no Windows | Não usar `--recurse`; enviar arquivos individualmente |
| Docker rebuild na VM (40+ min, OOM) | `docker compose up --build` ou `build:` no compose | `build:` comentado, `image:` fixo, nunca usar `--build` |
| `paimage: sacs-panel:latest` (YAML inválido) | Edição corrompida do bloco `panel:` pela IA anterior | Reescrito manualmente com bloco completo |
| `SACS_ANALYSIS_DUCKDB_URL` não chegava ao panel | Variável não estava no anchor `&sacs_env` | Adicionada no `seed` environment (âncora), todos herdam via `*sacs_env` |
| Caddy não subia na porta 80 | `nginx` do sistema ocupava a porta 80 | `sudo systemctl stop nginx && sudo systemctl disable nginx` |
| Porta SSH caindo em comandos longos | e2-micro sem swap, OOM silencioso durante `docker load` | `docker load` demora ~5 min na e2-micro; só aguardar |
| Painel abrindo como HTML cru (sem CSS/JS) em `/painel` | `handle_path` removia `/painel`; o Shiny emite assets *relativos* (`lib/`, `assets/`, `geo/`, `websocket/`) que, sem barra final na URL, o navegador resolvia na raiz → caíam no `respond` catch-all do Caddy | Caddyfile redireciona `/painel` → `/painel/` (308). Só recriar o caddy (`up -d --force-recreate caddy`); **não precisa rebuild** |
| `SACS_HOST` não aplicava; Caddy ficava em `:80` (HTTP-only) e o cert não saía | No `gcloud ssh --command "..."` pelo **PowerShell**, um `\$VAR` (ex.: `\$APP`) é comido pelo PowerShell → o `tee` escreveu o `.env` em `/.env` (raiz), não em `infra/compose/.env` | **Nunca** usar variável de shell (`$x`) dentro de `--command` no PowerShell; usar **caminho literal completo**. Conferir com `docker exec compose-caddy-1 printenv SACS_HOST` |
| Cert HTTPS não saía / falhava o desafio | `SACS_HOST` setado antes do DNS apontar para o IP | Conferir `nslookup <domínio> 8.8.8.8 → IP` **antes** de recriar o caddy; só então setar `SACS_HOST` |
| `docker load` enchia o disco (100%) / `growpart: command not found` | Imagem `all` (~1,4 GB tar + camada) não cabia no disco de 10 GB; Debian GCE não traz `growpart` | Disco 10→20 GB: `gcloud compute disks resize ... --size 20 --quiet`, depois na VM `sudo apt-get install -y cloud-guest-utils && sudo growpart /dev/sda 1 && sudo resize2fs /dev/sda1` (ao vivo, sem reboot). Alternativa: imagem enxuta `--build-arg EXTRAS=panel` |

---

## Configuração da VM atual

### `.env` em `infra/compose/.env` (na VM)

```env
SACS_HOST=climasus.app.br www.climasus.app.br
CADDY_HTTP_PORT=80
CADDY_HTTPS_PORT=443
```

Criado com (**use sempre o caminho literal — ver a armadilha do `$` na tabela de problemas**):
```bash
printf 'SACS_HOST=climasus.app.br www.climasus.app.br\nCADDY_HTTP_PORT=80\nCADDY_HTTPS_PORT=443\n' \
  | sudo tee /home/marlonresendefaria/painel_synth/infra/compose/.env
```

### Firewall GCP

A VM já tem tags `http-server` e `https-server` (portas 80 e 443 abertas via regras padrão GCP). Não é necessário criar regras adicionais para HTTP.

### nginx do host

Foi **parado e desabilitado**. Não reativar enquanto o caddy estiver rodando na porta 80:
```bash
sudo systemctl status nginx   # deve mostrar "disabled"
```

---

## Próximos passos sugeridos

### HTTPS com domínio (Caddy auto-TLS) — ✅ FEITO

Já no ar em `https://climasus.app.br/painel/` (+ `www`), cert Let's Encrypt automático. Passos
que foram executados (registro A `climasus.app.br`/`www` → `34.122.129.34` no registro.br):

```bash
# 1. conferir DNS ANTES (evita falhar o desafio ACME e bater rate-limit)
nslookup climasus.app.br 8.8.8.8        # precisa retornar 34.122.129.34
# 2. na VM, setar SACS_HOST (CAMINHO LITERAL — sem variável de shell) e recriar caddy
printf 'SACS_HOST=climasus.app.br www.climasus.app.br\nCADDY_HTTP_PORT=80\nCADDY_HTTPS_PORT=443\n' \
  | sudo tee /home/marlonresendefaria/painel_synth/infra/compose/.env
cd /home/marlonresendefaria/painel_synth
sudo docker compose -f infra/compose/docker-compose.yml up -d --force-recreate caddy
```

O Caddy busca o certificado Let's Encrypt automaticamente (portas 80/443 acessíveis). Para
adicionar/trocar de domínio: novo registro A → IP, atualizar `SACS_HOST`, recriar o caddy.

### Subir a API de inferência (opcional)

```bash
gcloud compute ssh instance-20260607-205434 --zone us-central1-c \
  --command "cd /home/marlonresendefaria/painel_synth && sudo docker compose -f infra/compose/docker-compose.yml up -d inference"
```

Acessível em `http://136.114.107.220/api/docs`. **Monitorar RAM** — pode pressionar o limite da e2-micro.

### Restart automático após reboot da VM

Os serviços já têm `restart: unless-stopped`. Mas o Docker precisa estar no autostart do sistema:
```bash
sudo systemctl enable docker
```

### Upgrade de VM (se RAM virar problema)

Parar VM no console GCP → mudar para `e2-small` (2 GB) ou `e2-medium` (4 GB) → ligar novamente. IP externo muda se não for estático — reservar IP estático se necessário.

---

## Diagnóstico rápido

```bash
# Estado dos containers
gcloud compute ssh instance-20260607-205434 --zone us-central1-c \
  --command "sudo docker compose -f /home/marlonresendefaria/painel_synth/infra/compose/docker-compose.yml ps"

# Logs do panel (últimas 50 linhas)
gcloud compute ssh instance-20260607-205434 --zone us-central1-c \
  --command "sudo docker logs compose-panel-1 --tail=50"

# Memória
gcloud compute ssh instance-20260607-205434 --zone us-central1-c \
  --command "free -h && sudo docker stats --no-stream"

# Testar externamente (IP atual via describe; barra final obrigatória)
IP=$(gcloud compute instances describe instance-20260607-205434 --zone us-central1-c \
  --format "value(networkInterfaces[0].accessConfigs[0].natIP)")
curl -sS -o /dev/null -w "painel/  HTTP %{http_code}\n" "http://$IP/painel/"
curl -sS -o /dev/null -w "shiny.js HTTP %{http_code}\n" "http://$IP/painel/lib/shiny-1.6.3/shiny.js"
```
