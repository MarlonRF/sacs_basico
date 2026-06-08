# Deploy do Painel SACS na GCP — Runbook Completo

> Guia autossuficiente para subir, atualizar e operar o painel SACS-Amazônia numa VM
> do Google Compute Engine. Escrito para você executar **sozinho**, sem depender de
> ninguém: cada passo traz o comando exato, **a lógica por trás** e os **erros comuns
> com a correção**.
>
> Snapshot do estado atual de produção (nomes, IP, etc.) vive em
> [`docs/plans/2026-06-08-handoff-deploy-gcp.md`](plans/2026-06-08-handoff-deploy-gcp.md).
> Este arquivo é o guia evergreen; o handoff é a "foto" do que está no ar hoje.

---

## 0. Visão geral — o modelo mental

Antes dos comandos, entenda **o que roda onde** e **por quê**. Se você entender esta
seção, o resto é mecânico.

```text
SEU WINDOWS (local)                         VM GCP (Debian, e2-micro)
─────────────────────                       ──────────────────────────────────
1. docker build  ─┐                          Internet :80/:443
2. docker save    │  panel.tar (~820 MB)         │
   (imagem .tar)  └────── scp /tmp ──────►   ┌───▼────────── caddy:2.8 ───────┐
                                             │  reverse proxy + auto-HTTPS    │
                                             │  /painel/ → panel:8050         │
                                             │  /api/*   → inference:8000     │
                                             └───┬────────────────────────────┘
                                                 │ (rede interna do compose)
                                        ┌────────▼─────────┐   ┌──────────────┐
                                        │  panel (Shiny)   │   │ seed (1x)    │
                                        │  :8050           │   │ gera sqlite  │
                                        └───┬──────────────┘   └──────┬───────┘
                                            │ lê                       │ escreve
                                            ▼                          ▼
                                     analysis.duckdb            runtime/sacs.sqlite
                                  (GCS público, HTTPS)          (volume docker)
```

### Cinco decisões de arquitetura (e o porquê de cada uma)

1. **Imagem é construída no Windows e enviada como `.tar`; NUNCA se builda na VM.**
   A e2-micro tem ~1 GB de RAM. `docker build`/`docker compose up --build` consome
   muito mais que isso e o kernel mata o processo (OOM) no meio — build de 40 min que
   nunca termina. Build local (máquina forte) → `docker save` → `scp` → `docker load`.

2. **Caddy na frente como reverse proxy.** O Shiny escuta em `:8050` (HTTP puro, sem
   TLS). O Caddy fica em `:80/:443`, faz HTTPS automático (Let's Encrypt) e roteia
   `/painel/` para o Shiny. Trocar o Caddyfile é barato (é um volume), não exige
   rebuild de imagem.

3. **Dados híbridos.** O painel lê de **duas** fontes:
   - `analysis.duckdb` (análise pesada — DLNM, HHWS): fica num **bucket GCS público**
     e é lido via DuckDB `httpfs` por HTTPS. Não pesa na VM.
   - `runtime/sacs.sqlite` (alertas operacionais): gerado pelo serviço `seed` dentro
     da VM, num volume Docker.
   A variável `SACS_ANALYSIS_DUCKDB_URL` controla a primeira.

4. **IP estático.** A e2-micro usa IP **efêmero** por padrão — muda toda vez que a VM
   é parada/religada, quebrando a URL e o certificado HTTPS. Reservamos um IP estático
   para o endereço nunca mudar (seção 2.6).

5. **Margem de RAM via swap + corte de overhead.** 1 GB de RAM não tem folga. Sem swap,
   qualquer pico (um `docker load`, um segundo container) vira OOM. Adicionamos swap
   (rede de proteção) e desligamos o Google Ops Agent (libera ~45–80 MiB). Detalhe na
   seção 2.7.

---

## 1. Pré-requisitos (no seu Windows)

| Ferramenta | Como conferir | Observação |
|---|---|---|
| Google Cloud SDK (`gcloud`) | `gcloud --version` | autenticado: `gcloud auth login` |
| Docker Desktop | `docker version` | precisa estar **rodando** para build/save |
| Projeto GCP definido | `gcloud config get-value project` | ex.: `dashboard-tcc` |
| Conta ativa | `gcloud config get-value account` | a conta com permissão no projeto |

```powershell
# Conferir tudo de uma vez (PowerShell)
gcloud --version
gcloud config get-value project
gcloud config get-value account
docker version
```

> **Por quê gcloud em vez de SSH puro?** O `gcloud compute ssh`/`scp` gerencia as chaves
> SSH automaticamente (via metadados da instância e o guest-agent da VM) e não exige IP
> fixo nem `known_hosts` manual. É o caminho de menor atrito no Windows.

---

## 2. Provisionar a VM (uma vez só)

### 2.1 Criar a instância

```bash
gcloud compute instances create instance-sacs \
  --zone us-central1-c \
  --machine-type e2-micro \
  --image-family debian-12 --image-project debian-cloud \
  --boot-disk-size 10GB --boot-disk-type pd-standard \
  --tags http-server,https-server
```

**Lógica das escolhas:**
- `e2-micro` em `us-central1` (ou `us-west1`/`us-east1`) entra no **Always Free tier**
  da GCP (1 instância/mês grátis). Subir para `e2-small`/`e2-medium` sai do free tier.
- `--tags http-server,https-server` é o que faz as regras de firewall padrão da GCP
  liberarem as portas **80 e 443**. Sem essas tags, o site fica inacessível.
- `pd-standard` é o disco mais barato (mas IOPS baixo — ver seção de erros). 10 GB é o
  mínimo confortável; o painel + imagem Docker ocupam ~7–8 GB.

### 2.2 Firewall — o que precisa estar aberto

As regras padrão da GCP, ativadas pelas tags, já bastam:

```bash
gcloud compute firewall-rules list \
  --filter="name~'default-allow-(http|https|ssh)'" \
  --format="table(name,allowed[].map().firewall_rule().list())"
# default-allow-http   tcp:80
# default-allow-https  tcp:443
# default-allow-ssh    tcp:22
```

> **NÃO** abra a porta `8050` (Shiny) para a internet. O Caddy alcança o painel pela
> rede interna do Docker (`panel:8050`), não pela porta do host. Expor 8050 direto pula
> o HTTPS e o roteamento. Mantenha público só 80/443 (Caddy) e 22 (SSH).

### 2.3 Instalar Docker + plugin compose na VM

```bash
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  curl -fsSL https://get.docker.com | sudo sh &&
  sudo systemctl enable --now docker &&
  docker compose version
"
```

`systemctl enable docker` garante que o Docker volte sozinho após um reboot da VM
(combinado com `restart: unless-stopped` nos serviços, o painel sobe sozinho).

### 2.4 Liberar a porta 80 (parar o nginx do host, se existir)

Algumas imagens trazem `nginx` ocupando a porta 80, o que impede o Caddy de subir:

```bash
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  sudo systemctl stop nginx 2>/dev/null; sudo systemctl disable nginx 2>/dev/null;
  sudo ss -ltnp | grep ':80 ' || echo 'porta 80 livre'
"
```

### 2.5 Estrutura de pastas na VM

O app vive em `/home/<seu-user>/painel_synth`. O `<seu-user>` é o dono do home (no
estado atual: `marlonresendefaria`); o usuário com que você entra via `gcloud` pode ser
outro (ex.: `Readone`), por isso muitos comandos usam `sudo`.

```bash
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  sudo mkdir -p /home/marlonresendefaria/painel_synth/infra/compose
"
```

### 2.6 Reservar IP estático (faça antes de configurar DNS/HTTPS)

Descubra o IP efêmero atual e **promova-o** a estático (assim a URL não muda):

```bash
# IP atual
gcloud compute instances describe instance-sacs --zone us-central1-c \
  --format="value(networkInterfaces[0].accessConfigs[0].natIP)"

# promover esse IP a estático (troque pelo IP retornado acima)
gcloud compute addresses create sacs-panel-ip \
  --addresses=<IP_ATUAL> --region=us-central1

# conferir (status deve virar IN_USE)
gcloud compute addresses describe sacs-panel-ip --region=us-central1 \
  --format="value(address,status)"
```

> **Custo:** a GCP cobra por qualquer IPv4 externo (~US$3/mês), efêmero ou estático. Ou
> seja: promover a estático **não aumenta** o custo de forma relevante — só fixa o que
> você já paga. Se um dia liberar a VM, lembre de soltar o IP: `gcloud compute addresses
> delete sacs-panel-ip --region=us-central1` (IP reservado e não usado também é cobrado).

### 2.7 Dar margem de RAM: swap + cortar o Ops Agent (grátis)

A e2-micro fica sufocada (~150 MiB livres no idle). Duas correções de custo zero:

```bash
gcloud compute ssh instance-sacs --zone us-central1-c --command '
  # --- swap de 1 GB (rede de proteção contra OOM) ---
  sudo fallocate -l 1G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=1024
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  grep -q "^/swapfile" /etc/fstab || echo "/swapfile none swap sw 0 0" | sudo tee -a /etc/fstab
  echo "vm.swappiness=10" | sudo tee /etc/sysctl.d/99-sacs.conf
  sudo sysctl -w vm.swappiness=10

  # --- desligar o Google Ops Agent (monitoramento; libera ~45-80 MiB) ---
  sudo systemctl stop google-cloud-ops-agent 2>/dev/null
  sudo systemctl disable google-cloud-ops-agent 2>/dev/null
'
```

**Lógica:**
- **`swappiness=10`** faz o kernel usar swap só sob pressão real (não para troca rotineira).
  Importante porque o `pd-standard` é lento — swap é rede de segurança, não memória de uso.
- **1 GB de swap** (não 2 GB) porque o disco de 10 GB fica apertado (~79% com o swapfile).
  Se você subir o disco (`gcloud compute disks resize`), pode usar 2 GB.
- **Cortar o Ops Agent** tira do caminho ~80 MiB de RSS (otelopscol + coletor). Você perde
  as métricas/logs da VM **no console do GCP**, mas continua tendo tudo via SSH
  (`free -h`, `docker stats`). Reverter: `sudo systemctl enable --now google-cloud-ops-agent`.
  **Não** mexa em `google-guest-agent-manager` nem em `sshd` — são o que mantêm seu SSH.

---

## 3. A arquitetura de dados (o que o painel lê)

### 3.1 Banco analítico no GCS (DuckDB via httpfs)

O `analysis.duckdb` (tabelas pré-computadas: `municipalities`, `alerts`, `dlnm`, `hhws`…)
fica num bucket GCS público e é lido por HTTPS — não ocupa disco/RAM da VM:

```text
https://storage.googleapis.com/climasus/analysis.duckdb
```

Como subir/atualizar esse banco:

```bash
# tornar o objeto legível publicamente (uma vez)
gsutil cp analysis.duckdb gs://climasus/analysis.duckdb
gsutil iam ch allUsers:objectViewer gs://climasus
```

No código (`src/sacs_core/analysis/store.py`), quando `SACS_ANALYSIS_DUCKDB_URL` está
setada, o painel faz `INSTALL httpfs; LOAD httpfs; ATTACH '<url>' (READ_ONLY)`. Por isso
o Dockerfile **pré-instala** a extensão `httpfs` no build (a VM pode não ter internet
para baixá-la em runtime).

### 3.2 SQLite operacional (gerado na VM)

O serviço `seed` roda **uma vez**, gera ~540 alertas sintéticos
(12 municípios × 45 dias) em `/app/data/runtime/sacs.sqlite` (volume `runtime_data`) e
encerra com código 0. O `panel` depende de `seed` ter terminado (`depends_on:
service_completed_successfully`).

---

## 4. Build da imagem (no seu Windows)

```powershell
cd C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth

# imagem completa (serve painel + inferência + etc.) — ~834 MB
docker build -f infra/compose/Dockerfile --build-arg EXTRAS=all -t sacs-panel:latest .

# OU imagem enxuta só do painel (mais leve, sem deps de inferência/treino)
docker build -f infra/compose/Dockerfile --build-arg EXTRAS=panel -t sacs-panel:latest .
```

**Lógica:**
- `EXTRAS=all` instala todos os extras do `pyproject.toml` (use se for rodar também a API
  de inferência na VM). `EXTRAS=panel` instala só o necessário ao Shiny (imagem menor).
- O build **precisa de internet** (baixa pacotes e pré-instala extensões DuckDB). Faça no
  Windows, onde há banda; a VM nunca builda.
- O `.dockerignore` exclui `.venv/`, `data/runtime/`, `*.duckdb`, `*.sqlite`, `panel.tar`
  etc. — sem isso a imagem incharia com gigabytes de dados locais.

```powershell
# salvar a imagem como tar para transporte (~820-860 MB)
docker save sacs-panel:latest -o panel.tar
```

---

## 5. Enviar e subir na VM

```powershell
# 1. enviar a imagem para /tmp (SEMPRE caminho absoluto; ver erros)
gcloud compute scp C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\panel.tar `
  instance-sacs:/tmp/panel.tar --zone us-central1-c

# 2. enviar compose + Caddyfile (se mudaram) para /tmp
gcloud compute scp C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\infra\compose\docker-compose.yml `
  instance-sacs:/tmp/docker-compose.yml --zone us-central1-c
gcloud compute scp C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\infra\compose\Caddyfile `
  instance-sacs:/tmp/Caddyfile --zone us-central1-c

# 3. na VM: mover arquivos pro lugar, carregar a imagem e subir
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  APP=/home/marlonresendefaria/painel_synth/infra/compose
  sudo mv /tmp/docker-compose.yml \$APP/docker-compose.yml
  sudo mv /tmp/Caddyfile          \$APP/Caddyfile
  sudo chown -R marlonresendefaria:marlonresendefaria \$APP
  cd /home/marlonresendefaria/painel_synth
  printf 'CADDY_HTTP_PORT=80\nCADDY_HTTPS_PORT=443\n' | sudo tee \$APP/.env
  sudo docker load -i /tmp/panel.tar
  sudo docker compose -f infra/compose/docker-compose.yml up -d caddy panel
"
```

**Lógica de cada detalhe:**
- **`scp` para `/tmp`, depois `sudo mv`** — o `pscp.exe` (usado pelo gcloud no Windows)
  não consegue escrever direto no home de outro usuário (permission denied). `/tmp` é
  gravável por todos; depois movemos com `sudo`.
- **`docker load` demora ~5 min** na e2-micro (descompacta ~820 MB → ~1.8 GB de layers).
  Não é travamento — aguarde. (O swap da seção 2.7 evita OOM aqui.)
- **`up -d caddy panel`** sobe só esses dois serviços (e o `seed`, por dependência). NÃO
  subimos mlflow/postgres/minio juntos — não cabem em 1 GB de RAM.
- **`.env` com `CADDY_HTTP_PORT=80`** — o compose mapeia `${CADDY_HTTP_PORT:-8080}:80`.
  Sem o `.env`, o Caddy ficaria em 8080 (padrão local), não na porta 80 pública.
- **NUNCA `--build`** no `up`. Repetindo porque é o erro nº 1: ele tenta buildar na VM e
  causa OOM.

Verifique:

```bash
gcloud compute ssh instance-sacs --zone us-central1-c --command \
  "sudo docker compose -f /home/marlonresendefaria/painel_synth/infra/compose/docker-compose.yml ps"
# compose-caddy-1  Up   0.0.0.0:80->80, 0.0.0.0:443->443
# compose-panel-1  Up   0.0.0.0:8050->8050
# compose-seed-1   Exited (0)        ← normal: rodou uma vez e terminou
```

---

## 6. Caddy e o subpath `/painel/` — A PARTE QUE MAIS DÁ DOR DE CABEÇA

### 6.1 O sintoma

Você abre `http://SEU_IP/painel` e a página aparece como **HTML cru, sem CSS nem JS** —
só links e dropdowns sem estilo. A interatividade não funciona.

### 6.2 A causa (entenda, é sutil)

O Shiny for Python emite **todas** as URLs de assets de forma **relativa** (sem barra
inicial): `lib/shiny-1.6.3/shiny.js`, `assets/...`, `geo/...`, e até o websocket é
montado a partir de `window.location.pathname`. O navegador resolve URLs relativas
**contra a URL do documento**:

| Você acessa | Base do documento | `lib/shiny.js` vira | Resultado |
|---|---|---|---|
| `/painel` (sem barra) | `/` (raiz) | `/lib/shiny.js` | cai no catch-all do Caddy → texto puro → **HTML cru** |
| `/painel/` (com barra) | `/painel/` | `/painel/lib/shiny.js` | Caddy tira `/painel` → `panel:8050` → **funciona** |

Ou seja: **a barra final é obrigatória**. O Caddy usa `handle_path /painel/*`, que remove
o prefixo `/painel` antes de repassar (o Shiny só conhece a rota `/`).

### 6.3 O Caddyfile correto

Este é o conteúdo de `infra/compose/Caddyfile` que resolve tudo (o redirect da barra é a
chave):

```caddyfile
# SACS_HOST controla o bind:
#   Local Docker  : deixe sem setar  → :80 (porta 8080 do host via compose)
#   VM (HTTPS)    : SACS_HOST=sacs.seu-dominio.org → Caddy auto-TLS
{$SACS_HOST::80} {
	handle_path /api/* {
		reverse_proxy inference:8000
	}

	# O Shiny emite URLs de assets RELATIVAS (lib/, assets/, geo/, websocket/).
	# Sem a barra final, o navegador resolve esses assets na raiz do domínio,
	# onde caem no catch-all abaixo (texto puro) → página renderiza como HTML cru.
	# Redireciona o caminho sem barra para a forma com barra final, primeiro.
	@bare_subpath path /painel /dev
	handle @bare_subpath {
		redir {http.request.uri.path}/ 308
	}

	handle_path /painel/* {
		reverse_proxy panel:8050
	}

	handle_path /dev/* {
		reverse_proxy panel:8050
	}

	handle {
		respond "SACS-Amazonia: use /painel/ ou /api/docs" 200
	}
}
```

### 6.4 Aplicar uma mudança só no Caddyfile (sem rebuild!)

O Caddyfile é um **volume** (`./Caddyfile:/etc/caddy/Caddyfile:ro`), então mudar é barato:

```powershell
gcloud compute scp C:\...\painel_synth\infra\compose\Caddyfile `
  instance-sacs:/tmp/Caddyfile --zone us-central1-c
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  sudo mv /tmp/Caddyfile /home/marlonresendefaria/painel_synth/infra/compose/Caddyfile
  cd /home/marlonresendefaria/painel_synth
  sudo docker compose -f infra/compose/docker-compose.yml up -d --force-recreate caddy
"
```

> **Dica:** valide o Caddyfile antes de subir, no Windows:
> ```powershell
> docker run --rm -e SACS_HOST=":80" -v "C:\...\Caddyfile:/etc/caddy/Caddyfile:ro" `
>   caddy:2.8-alpine caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
> ```

---

## 7. HTTPS com domínio (Caddy auto-TLS)

Pré-requisito: **IP estático** (seção 2.6) e um **domínio** que você controle.

### 7.1 Criar o registro DNS

No seu provedor de DNS (ex.: registro.br), crie um registro **A** apontando para o IP:

```text
sacs.seu-dominio.org   A   <IP_ESTATICO>
```

### 7.2 ESPERAR o DNS propagar e CONFERIR antes de ativar

```powershell
nslookup sacs.seu-dominio.org 8.8.8.8
# precisa retornar o IP estático ANTES do próximo passo
```

> ⚠️ **Não** sete `SACS_HOST` antes do DNS resolver para o IP. O Caddy tentaria o
> certificado, falharia o desafio (ACME) em loop e pode bater no **rate-limit da Let's
> Encrypt** (bloqueio de horas). Confirme o `nslookup` primeiro.

### 7.3 Ativar o HTTPS

```bash
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  APP=/home/marlonresendefaria/painel_synth/infra/compose
  printf 'SACS_HOST=sacs.seu-dominio.org\nCADDY_HTTP_PORT=80\nCADDY_HTTPS_PORT=443\n' | sudo tee \$APP/.env
  cd /home/marlonresendefaria/painel_synth
  sudo docker compose -f infra/compose/docker-compose.yml up -d --force-recreate caddy
"
```

O Caddy detecta o domínio, busca o certificado Let's Encrypt automaticamente (via porta
80/443, que precisam estar acessíveis) e passa a servir `https://sacs.seu-dominio.org/painel/`.

> O aviso **"Não seguro"** do Firefox/Chrome em `http://IP` é normal e esperado **sem
> domínio** — HTTP puro não é criptografado. Some assim que o HTTPS com domínio estiver no ar.

---

## 8. Fluxo de atualização (quando você mudar o código)

O ciclo completo, do zero, sempre no Windows → VM:

```powershell
cd C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth

# 1. build local
docker build -f infra/compose/Dockerfile --build-arg EXTRAS=all -t sacs-panel:latest .

# 2. salvar tar
docker save sacs-panel:latest -o panel.tar

# 3. enviar tar (caminho absoluto!)
gcloud compute scp C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\panel.tar `
  instance-sacs:/tmp/panel.tar --zone us-central1-c

# 4. na VM: liberar espaço, recarregar imagem, recriar só o painel
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  cd /home/marlonresendefaria/painel_synth
  sudo docker image prune -f                       # abre espaço em disco
  sudo docker load -i /tmp/panel.tar               # ~5 min, aguarde
  sudo rm -f /tmp/panel.tar                         # libera ~820 MB do disco
  sudo docker compose -f infra/compose/docker-compose.yml up -d --force-recreate panel
"
```

> Se mudou **só** o `docker-compose.yml` ou o `Caddyfile`, pule o build/load: envie só o
> arquivo (seção 6.4) e `--force-recreate` o serviço afetado.

---

## 8.1 Alterar o painel SEM rebuild e SEM derrubar a VM/Docker

Mudou **só código** do painel (`app.py`, um arquivo em `www/`, lógica em `src/sacs_core`)?
Você **não** precisa rebuildar a imagem nem reiniciar a VM. Três métodos, do mais rápido ao
mais permanente — use o **1** para iterar e o **3** para "fixar" no fim.

> **Por que existe esse problema:** o código é copiado **para dentro da imagem** no build
> (`COPY apps ./apps` no Dockerfile). Então a imagem que está rodando tem uma "foto" do
> código. Mudar o arquivo local não muda o que roda na VM até você reenviar de algum jeito.

### Método 1 — Hot-patch (rápido, sem rebuild) ⭐ para iterar

Copia o arquivo para dentro do container em execução e reinicia **só** esse container
(~10 s; a VM, o Docker e o Caddy continuam de pé):

```powershell
# 1. envie o arquivo alterado para /tmp na VM (caminho absoluto!)
gcloud compute scp C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\apps\panel\app.py `
  instance-sacs:/tmp/app.py --zone us-central1-c
# 2. copie para dentro do container e reinicie SÓ o painel
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  sudo docker cp /tmp/app.py compose-panel-1:/app/apps/panel/app.py
  sudo docker restart compose-panel-1
"
```

Caminhos dentro do container (WORKDIR `/app`):

| Arquivo no repo | Destino no container |
|---|---|
| `apps/panel/app.py` | `compose-panel-1:/app/apps/panel/app.py` |
| `apps/panel/www/<arquivo>` | `compose-panel-1:/app/apps/panel/www/<arquivo>` |
| `src/sacs_core/<arquivo>` | `compose-panel-1:/app/src/sacs_core/<arquivo>` |

⚠️ **É efêmero.** O hot-patch vive na camada gravável do container. Sobrevive a
`docker restart`, mas **some** se o container for recriado (`up -d --force-recreate`, ou
`docker load` de uma imagem nova). Por isso: **sempre comite a mudança no repo** e, quando
quiser torná-la definitiva, rebuilde (Método 3).

### Método 2 — Bind-mount (sustentável, para fases de muita iteração)

Monta o código do host **por cima** da imagem. Aí cada mudança vira só "enviar arquivo +
reiniciar o painel", sem `docker cp`. Setup uma vez:

1. No `docker-compose.yml`, serviço `panel`, adicione os volumes do código:

   ```yaml
   panel:
     volumes:
       - runtime_data:/app/data/runtime
       - ../../apps:/app/apps:ro      # código do painel (inclui www/)
       - ../../src:/app/src:ro        # só se mexer no core
   ```

2. Garanta que o código exista na VM (uma vez) — empacote e envie (evita `scp --recurse`,
   que é bugado no Windows):

   ```powershell
   cd C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth
   tar -czf apps.tgz apps src
   gcloud compute scp apps.tgz instance-sacs:/tmp/ --zone us-central1-c
   gcloud compute ssh instance-sacs --zone us-central1-c --command "
     sudo tar -xzf /tmp/apps.tgz -C /home/marlonresendefaria/painel_synth/
   "
   ```

3. Recrie o painel: `sudo docker compose -f infra/compose/docker-compose.yml up -d --force-recreate panel`.

Depois, cada alteração = `scp` do arquivo para o path montado + `sudo docker compose
restart panel`. **Trade-off:** o código rodando passa a ser o do host (pode divergir da
imagem). Mantenha o repo como fonte da verdade e rebuilde de tempos em tempos.

### Método 3 — Rebuild (canônico, permanente)

A única forma de "assar" a mudança **na imagem** (sobrevive a qualquer recriação). É o
fluxo da seção 8: build no Windows → `docker save` → `scp` → `docker load` →
`up -d --force-recreate panel`. Faça ao fechar um conjunto de mudanças.

### Resumo

| Mudou | Método | Rebuild? | O que reinicia |
|---|---|---|---|
| 1 arquivo, teste rápido | 1 (hot-patch) | não | só o container `panel` (~10 s) |
| Iteração intensa | 2 (bind-mount) | não | só o `panel` no restart |
| Dependência (`pyproject.toml`) ou versão final | 3 (rebuild) | **sim** | só o `panel` no `load`/recreate |

> Em **todos** os métodos a **VM, o Docker e o Caddy continuam no ar**. "Derrubar a VM"
> nunca é necessário para mexer no painel — no máximo o container `panel` pisca por alguns
> segundos enquanto o Shiny reinicia.

### Exemplo real: o modal de aviso MVP

O aviso "Versão MVP e Dados Sintéticos" foi adicionado assim, com o painel no ar:
`_MVP_NOTICE_MODAL` + `_MVP_NOTICE_SCRIPT` em `apps/panel/app.py` (modal Bootstrap +
`sessionStorage` → aparece 1× por sessão do navegador), depois **Método 1** (hot-patch).
Zero rebuild, ~10 s de restart do painel.

---

## 9. Diagnóstico rápido

```bash
# Estado dos containers
gcloud compute ssh instance-sacs --zone us-central1-c --command \
  "sudo docker compose -f /home/marlonresendefaria/painel_synth/infra/compose/docker-compose.yml ps"

# Logs do painel (últimas 50 linhas)
gcloud compute ssh instance-sacs --zone us-central1-c --command \
  "sudo docker logs compose-panel-1 --tail=50"

# Memória, swap e uso por container
gcloud compute ssh instance-sacs --zone us-central1-c --command \
  "free -h; echo; sudo docker stats --no-stream"
```

```powershell
# Testar de fora (descubra o IP, teste redirect + asset). Barra final obrigatória!
$ip = gcloud compute instances describe instance-sacs --zone us-central1-c `
  --format="value(networkInterfaces[0].accessConfigs[0].natIP)"
curl.exe -sS -o NUL -w "painel  -> HTTP %{http_code} redir=%{redirect_url}`n" "http://$ip/painel"
curl.exe -sS -o NUL -w "painel/ -> HTTP %{http_code}`n" "http://$ip/painel/"
curl.exe -sS -o NUL -w "shiny.js-> HTTP %{http_code}`n" "http://$ip/painel/lib/shiny-1.6.3/shiny.js"
# esperado: 308 -> /painel/ ; 200 ; 200
```

---

## 10. Erros comuns e como corrigir

| Sintoma | Causa | Correção |
|---|---|---|
| **Painel abre como HTML cru (sem CSS/JS)** | Acessou `/painel` sem barra final; assets relativos do Shiny resolvem na raiz e caem no catch-all do Caddy | Use `/painel/` **com barra**. O Caddyfile (seção 6.3) já redireciona `/painel`→`/painel/` (308). Confirme com o curl da seção 9. |
| `docker compose up` trava / VM reinicia sozinha | `--build` na e2-micro → OOM | **Nunca** use `--build` na VM. Build no Windows, envie o `.tar`. |
| `docker load` parece travado por minutos | Normal na e2-micro (~5 min para ~820 MB) | Aguarde. Garanta o swap (2.7) para não dar OOM. |
| `pscp: permission denied` ao enviar p/ home | `pscp.exe` não escreve no home de outro user | Envie para `/tmp/`, depois `sudo mv` para o destino. |
| `pscp: No such file or directory` | Caminho **relativo** no `scp` | Use **caminho absoluto** no source (`C:\Users\...`). |
| Mudança no `.env`/`SACS_HOST` "não aplica"; arquivo aparece em lugar errado (ex.: `/.env`) | `\$VAR` dentro de `gcloud ssh --command "..."` no **PowerShell** é comido pelo PowerShell antes de chegar na VM | **Nunca** use variável de shell (`$x`) dentro de `--command` no PowerShell — use **caminho literal completo**. Confira o efeito com `docker exec <container> printenv <VAR>`. |
| Cert HTTPS não sai / Caddy fica HTTP-only | DNS ainda não aponta pro IP, **ou** `SACS_HOST` não chegou no container | `nslookup dominio 8.8.8.8 → IP` antes; depois `docker exec compose-caddy-1 printenv SACS_HOST` deve mostrar o domínio (não `:80`). |
| `pscp --recurse` quebra com `~/` | Bug do wrapper pscp do gcloud no Windows | Não use `--recurse`; envie arquivos individualmente. |
| `Store key in cache? (y/n)` no `scp`/`ssh` | Host key novo (IP mudou ou primeira conexão) | Responda `y` uma vez; em scripts não-interativos, conecte manualmente uma vez antes. |
| URL/HTTPS para de funcionar após reiniciar a VM | IP **efêmero** mudou | Reserve **IP estático** (seção 2.6). Descubra o IP novo com `gcloud ... describe`. |
| Caddy não sobe na porta 80 | `nginx` do host ocupa a 80 | `sudo systemctl stop nginx && sudo systemctl disable nginx` (seção 2.4). |
| Caddy fica na 8080, não na 80 | Falta `.env` com `CADDY_HTTP_PORT=80` na VM | Crie o `.env` em `infra/compose/.env` (seção 5). |
| `SACS_ANALYSIS_DUCKDB_URL` não chega ao painel | Var fora do anchor `&sacs_env` do compose | Defina no `environment: &sacs_env` do serviço `seed`; os demais herdam via `*sacs_env`. |
| Certificado HTTPS falha em loop / rate-limit | `SACS_HOST` setado antes do DNS resolver | Confira `nslookup` apontando pro IP **antes** de setar `SACS_HOST` (seção 7.2). |
| `paimage: sacs-panel:latest` / YAML inválido | Edição corrompeu o bloco `panel:` do compose | Reescreva o bloco completo do serviço; valide com `docker compose config`. |
| OOM / painel reiniciando sob carga | 1 GB de RAM sem folga | Aplique swap + corte do Ops Agent (2.7); se persistir, suba para `e2-small`/`e2-medium`. |
| `swapon: command not found` (não-sudo) | `/sbin` fora do PATH em shell não-login | Cosmético. Use `sudo swapon ...` ou `cat /proc/swaps` para checar. |
| `docker load` falha por falta de espaço | Disco cheio (swapfile + imagens) | `sudo docker image prune -f`; remova `/tmp/panel.tar` antigo; ou aumente o disco. |
| Disco em ~80% | Swapfile (1 GB) + imagens | Normal. Antes de cada `docker load`, rode `docker image prune -f`. |

---

## 11. Manutenção

### Reboot da VM
Os serviços têm `restart: unless-stopped` e o Docker está no autostart
(`systemctl enable docker`), então o painel sobe sozinho. Com IP estático, a URL não muda.

### Limpeza de disco
```bash
sudo docker image prune -f      # remove imagens órfãs (após cada deploy)
sudo docker system df           # ver uso de disco do Docker
```

### Crescer o boot disk (sem downtime)

O disco padrão de 10 GB **não comporta** a imagem `all` (~1,4 GB de tar + a camada nova no
`docker load`). A produção foi crescida para **20 GB**. Resize é **ao vivo** (sem reboot),
mas o GCP só aumenta o *bloco* — você precisa estender a **partição** e o **filesystem** à mão:

```bash
# 1. aumentar o disco no GCP (PERMANENTE — não dá para reduzir depois)
gcloud compute disks resize instance-sacs --size 20 --zone us-central1-c --quiet
# 2. na VM: estender partição + ext4 (growpart NÃO vem instalado no Debian GCE)
gcloud compute ssh instance-sacs --zone us-central1-c --command "
  sudo apt-get update -qq && sudo apt-get install -y -qq cloud-guest-utils
  sudo growpart /dev/sda 1
  sudo resize2fs /dev/sda1
  df -h /
"
```

> Custo: pd-standard ~US\$0,04/GB·mês (+10 GB ≈ +US\$0,40/mês). O disco **não pode ser
> reduzido** depois — só crescer. Alternativa para evitar crescer: buildar a imagem enxuta
> com `--build-arg EXTRAS=panel` (sem deps de inferência/treino), que cabe no disco de 10 GB.

### Upgrade de máquina (se a RAM virar gargalo de verdade)
```bash
gcloud compute instances stop  instance-sacs --zone us-central1-c
gcloud compute instances set-machine-type instance-sacs --zone us-central1-c \
  --machine-type e2-small      # 2 GB (~US$12/mês) | e2-medium = 4 GB (~US$24/mês)
gcloud compute instances start instance-sacs --zone us-central1-c
# Com IP estático, o endereço NÃO muda. Sai do free tier.
```
> Antes de gastar: meça o gargalo. Em geral CPU está folgada e o problema é **margem de
> RAM**, resolvido de graça com swap + corte do Ops Agent (2.7). Só suba a máquina se for
> rodar painel + inferência (e2-small) ou o stack completo (e2-medium).

### Subir a API de inferência (opcional)
```bash
gcloud compute ssh instance-sacs --zone us-central1-c --command \
  "cd /home/marlonresendefaria/painel_synth && \
   sudo docker compose -f infra/compose/docker-compose.yml up -d inference"
# fica em http://SEU_IP/api/docs — MONITORE a RAM (free -h); pode estourar a e2-micro
```

---

## 12. Variáveis de ambiente úteis

| Var | Default | Para quê |
|---|---|---|
| `SACS_HOST` | `:80` | bind do Caddy; setar para o **domínio** liga o auto-HTTPS |
| `CADDY_HTTP_PORT` / `CADDY_HTTPS_PORT` | `8080` / `8443` | portas do host pro Caddy; na VM use `80` / `443` |
| `SACS_ANALYSIS_DUCKDB_URL` | URL do GCS | banco analítico remoto (DuckDB httpfs) |
| `SACS_MAP_ENGINE` | `maplibre` | `plotly` (Tier 1) \| `maplibre` (Tier 2/3, PMTiles) |
| `SACS_MAP_SCOPE` | `brasil` | `brasil` \| `amazonia` \| `alerts` (engine plotly) |
| `SACS_MAP_STYLE` / `SACS_MAP_BASEMAP` | `carto-positron` | use `white-bg` / `none` se a VM não tiver internet |
| `SACS_PMTILES_URL` | `geo/municipios.pmtiles` | engine maplibre; em prod, URL do GCS+CDN |
| `SACS_PANEL_HOST` / `SACS_PANEL_PORT` | `0.0.0.0` / `8050` | bind do Shiny |

### PMTiles via GCS + Cloud CDN (engine maplibre em produção)
O engine `maplibre` renderiza polígonos a partir de um **PMTiles** no navegador (a
geometria não passa pelo websocket — só o payload `{cod_ibge: cor}`). Em dev o app serve
o `.pmtiles` em `/geo`. Em produção, sirva do GCS:

```bash
gsutil cp municipios.pmtiles gs://<bucket>/municipios.pmtiles
gsutil setmeta -h "Cache-Control: public, max-age=31536000, immutable" gs://<bucket>/municipios.pmtiles
# CORS (PMTiles faz fetch + Range cross-origin):
#   [{"origin":["https://sacs.seu-dominio.org"],"method":["GET","HEAD"],
#     "responseHeader":["Range","Content-Range","Content-Length"],"maxAgeSeconds":3600}]
gsutil cors set cors.json gs://<bucket>
```
Depois aponte: `SACS_MAP_ENGINE=maplibre` e `SACS_PMTILES_URL=https://<cdn-host>/municipios.pmtiles`.
GCS suporta HTTP Range nativamente (requisito do PMTiles).

---

## 13. Rodar localmente (sem Docker, para desenvolver)

```powershell
cd painel_synth
.venv\Scripts\Activate.ps1
shiny run apps/panel/app.py --port 8050      # http://127.0.0.1:8050
# mapa mais leve:
$env:SACS_MAP_SCOPE = "amazonia"             # ou "alerts"
```

Local você acessa em `/` (sem subpath), então não há o problema da barra final — esse só
aparece atrás do Caddy em `/painel/`.

---

## Apêndice — referência rápida (copia e cola)

```bash
ZONE=us-central1-c ; VM=instance-sacs ; APP=/home/marlonresendefaria/painel_synth

# IP atual
gcloud compute instances describe $VM --zone $ZONE --format="value(networkInterfaces[0].accessConfigs[0].natIP)"
# estado
gcloud compute ssh $VM --zone $ZONE --command "sudo docker compose -f $APP/infra/compose/docker-compose.yml ps"
# logs
gcloud compute ssh $VM --zone $ZONE --command "sudo docker logs compose-panel-1 --tail=50"
# recriar painel / caddy
gcloud compute ssh $VM --zone $ZONE --command "cd $APP && sudo docker compose -f infra/compose/docker-compose.yml up -d --force-recreate panel"
```

> **Regra de ouro:** build no Windows, nunca na VM. Caddyfile/compose são volumes (baratos
> de trocar). A URL é sempre `/painel/` **com barra**. IP estático + swap = produção estável.
