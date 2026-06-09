# SACS-Amazônia — Painel de Monitoramento

Painel interativo para visualização e análise de alertas de ondas de calor no Brasil, com ênfase na Amazônia Legal.

Desenvolvido pela **Fiocruz Rondônia** e **INCT Conexão**, como parte do projeto [ClimaSUS](https://climasus.github.io/).

> **MVP com dados sintéticos.** Esta versão usa dados gerados artificialmente para validação da arquitetura. Nenhuma análise ou decisão deve ser baseada nas informações exibidas.

---

## O que é o SACS

O **Sistema de Alerta de Clima e Saúde (SACS)** monitora condições climáticas extremas em todo o Brasil, com atenção especial à Amazônia Legal. Integrando temperatura, Índice de Calor (HI) e risco de mortalidade, o sistema gera alertas por município com horizonte de previsão de até 7 dias.

**Demonstração:** [climasus.app.br/painel](https://climasus.app.br/painel/)

---

## Pré-requisitos

- Python 3.11+
- (Opcional) Docker e Docker Compose

---

## Instalação e execução local

### Sem Docker

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[all]"
Copy-Item .env.example .env

# Popula o banco com dados sintéticos
sacs-seed-synthetic

# Inicia o painel
shiny run apps/panel/app.py --reload --port 8050
```

Painel disponível em: <http://127.0.0.1:8050>

### Com Docker Compose

```bash
docker compose -f infra/compose/docker-compose.yml up --build
```

Painel disponível em: <http://localhost:8050>

---

## Estrutura do projeto

```text
painel_synth/
├── apps/
│   └── panel/
│       ├── app.py          # UI e lógica do servidor (Shiny for Python)
│       └── www/            # Assets estáticos (CSS, JS, logos, ícones)
├── src/
│   └── sacs_core/
│       ├── analysis/       # Gráficos DLNM e store de dados analíticos
│       ├── db.py           # Acesso ao banco de alertas
│       ├── geo.py          # Geometrias, mapa e severidade hex
│       ├── hhws.py         # Métricas do classificador HHWS
│       ├── schemas.py      # Contratos de dados (Pydantic)
│       ├── severity.py     # Labels e ordenação de severidade
│       └── synthetic/      # Geração de dados sintéticos
├── infra/
│   └── compose/            # Docker Compose do painel
├── pyproject.toml          # Dependências e configuração do pacote
└── .env.example            # Variáveis de ambiente necessárias
```

---

## Contrato mínimo de alerta

O painel consome registros com os seguintes campos:

| Campo | Tipo | Descrição |
| --- | --- | --- |
| `municipality_code` | `str` | Código IBGE (7 dígitos) |
| `municipality_name` | `str` | Nome do município |
| `uf` | `str` | Sigla do estado (ex: `"RO"`) |
| `valid_from` | `datetime` | Início da validade do alerta |
| `severity` | `enum` | `green` · `yellow` · `orange` · `red` · `extreme` |
| `heat_index_c` | `float` | Índice de calor em °C |
| `excess_mort_pct` | `float` | Excesso de mortalidade estimado (%) |

O schema completo está em [`src/sacs_core/schemas.py`](src/sacs_core/schemas.py).

---

## Páginas do painel

| Página | Descrição |
| --- | --- |
| **Home** | Mapa de severidade por município + tabela filtrada por estado |
| **Explorar dados** | Tabela climática, ciclo sazonal e previsão de temperatura/HI |
| **Análise** | Modelos DLNM (superfície RR, lag, cumulativo) e métricas HHWS |
| **Futuras Melhorias** | Roadmap público e link para formulário de feedback |
| **Sobre** | Equipe e apoiadores |

---

## Variáveis de ambiente

Copie `.env.example` para `.env` e ajuste conforme necessário:

```env
SACS_MAP_SCOPE=brasil          # brasil | amazonia
SACS_MAP_ENGINE=plotly         # plotly | maplibre
SACS_MAP_AUTOREFRESH_SECONDS=0 # 0 = sem auto-refresh
```

---

## Contribuir e reportar

Para reportar bugs ou enviar sugestões: [formulário de feedback](https://forms.gle/2rhXA1hJRoRmHLfr9)

---

## Equipe

| Nome | Papel | Instituição |
| --- | --- | --- |
| Dr. Max Anjos | Coordenador e Mantenedor Principal | FIOCRUZ Rondônia (CCSRO) |
| Marlon Resende Faria | Desenvolvedor Sênior R/Python | Universidade de São Paulo (USP) |
| Andrey Araújo | Contribuidor | INCT-CONEXÃO |
| Thauã Menezes | Contribuidor | INCT-CONEXÃO |
| Nathalia Albuquerque | Contribuidora | INCT-CONEXÃO |
