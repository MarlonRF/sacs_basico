# Plano A — Geração dos dados prontos (DLNM + resumos) no `climasus_synthetic_datasets`

> **Para quem implementa (Codex/outra IA):** este plano é executado **dentro do projeto
> de dados sintéticos**, não no painel. Ele produz um conjunto de **artefatos prontos**
> (parquet + JSON) que o painel SACS apenas lê e desenha (ver Plano B). O painel **nunca**
> calcula DLNM. Siga os caminhos absolutos exatamente como escritos.

- **Projeto-alvo (onde você trabalha):** `C:\Users\Readone\Desktop\PROJETOS\CLIMA_SUS\climasus_synthetic_datasets`
- **Projeto de origem do estimador DLNM (apenas para copiar código):** `C:\Users\Readone\Desktop\PROJETOS\decisao-risco-ml-saude-clima\decisao-risco-ml-saude-clima`
- **Destino padrão dos artefatos (consumidos pelo painel):** `C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\data\analysis`

---

## 0. Objetivo e princípio

Gerar, **offline e de forma reprodutível**, os dados que alimentam duas páginas do painel:

1. **"Explorar dados"** — resumo dos dados do SUS (óbitos/internações) + clima/meteorologia + previsão.
2. **"Análise"** — os 6 gráficos DLNM (calculados aqui, salvos prontos).

O usuário precisa **escolher a escala temporal e os municípios** na linha de comando. Tudo
o mais é igual ao pipeline já existente (`scripts/build_10y_panel.py`), que deve ser reusado
ao máximo.

### Decisão técnica central (não altere sem entender)

O gerador deste projeto (`dgp/mortality.py` → `dgp/dlnm.py`) calibra o risco por
**temperatura de referência fixa** (`amazon_defaults()`: `rr_hot_max=1.30` em
`delta_hot_ref=5 °C` acima da MMT) e gera óbitos a partir da coluna **`temperatura_media`**.
Portanto:

- O DLNM **deve ser ajustado na mesma coluna `temperatura_media`** (configurável via
  `--temp-col`, default `temperatura_media`). Ajustar em outra coluna quebra a validação.
- A "verdade" do gerador para a curva de validação é **`rr_temperature(grade, params)`**
  (função já existente em `dgp/dlnm.py`), que é exatamente o RR cumulativo de equilíbrio
  (porque os pesos de lag somam 1).
- **Não** use o critério "RR(p99) ≈ 1,30": esse número era específico da calibração por
  percentil do notebook `10_dlnm_didatico.ipynb`. Aqui o critério de aceite é
  **"DLNM ajustado ≈ `rr_temperature`"** (erro médio pequeno) e **mínimo da curva ≈ MMT**.

---

## 1. Dependências e empacotamento

No `pyproject.toml` do projeto-alvo, adicionar um extra opcional (o core do projeto **não**
deve passar a exigir statsmodels):

```toml
[project.optional-dependencies]
dlnm = ["statsmodels>=0.14", "patsy>=0.5"]
```

Instalação para desenvolvimento: `pip install -e ".[dlnm,eval]"`.

---

## 2. Código novo (todos no projeto-alvo)

### 2.1 `src/climasus_synth/estimation/__init__.py`
Vazio (ou export dos nomes públicos). **Import-leve** (não importar statsmodels no `__init__`).

### 2.2 `src/climasus_synth/estimation/dlnm_fit.py` — VENDORIZADO
Copiar **integralmente** o conteúdo de
`decisao-risco-ml-saude-clima/.../src/risk_decision/dlnm.py` (229 linhas). Cabeçalho de
atribuição obrigatório:

```python
"""DLNM estimator (cross-basis + GLM quasi-Poisson).

Vendorizado de `decisao-risco-ml-saude-clima/src/risk_decision/dlnm.py`
(implementação didática de Distributed Lag Non-linear Models, Gasparrini et al.).
Mantido aqui para que a geração de artefatos seja autocontida e reprodutível.
"""
```

Funções que precisam existir após a cópia (não renomear):
`make_crossbasis`, `fit_dlnm`, `predict_relative_risk`, `attributable_burden`,
`sample_coefficients` (dependência interna de `attributable_burden`), e os helpers
privados (`_lag_matrix`, `_transform`, `_cross_vector`, `_cb_params`, `_cb_names`,
`_attribution_design`).

### 2.3 `src/climasus_synth/estimation/controls.py`
Copiar **exatamente** `make_controls` do notebook 10 (célula de código da Seção 4). Código
final esperado:

```python
"""Controles do GLM: dummies de dia da semana + spline sazonal longa.

Extraído de `decisao-risco-ml-saude-clima/notebooks/10_dlnm_didatico.ipynb` (Seção 4).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from patsy import dmatrix


def make_controls(dates: pd.Series) -> pd.DataFrame:
    """Dia da semana (one-hot, drop_first) + spline cúbica restrita no tempo (≈4 df/ano)."""
    dow = pd.get_dummies(
        pd.to_datetime(dates).dt.dayofweek,
        prefix="dow",
        drop_first=True,
        dtype=float,
    ).reset_index(drop=True)

    t = np.arange(len(dates))
    years = (pd.to_datetime(dates).max() - pd.to_datetime(dates).min()).days / 365.25
    df_season = max(4, int(round(years)))
    season = dmatrix(f"cr(t, df={df_season}) - 1", {"t": t}, return_type="dataframe")
    return pd.concat([dow, season.reset_index(drop=True)], axis=1)
```

### 2.4 `src/climasus_synth/analysis/__init__.py`
Vazio.

### 2.5 `src/climasus_synth/analysis/dlnm_artifacts.py` — orquestrador
Função pública `build_dlnm_artifacts(...)` que recebe os painéis já gerados + parâmetros e
escreve os artefatos. Assinatura sugerida:

```python
def build_dlnm_artifacts(
    *,
    climate: pd.DataFrame,        # painel clima (multi-município), colunas: uf, municipio_codigo, date, temperatura_*, umidade_media, precipitacao_mm, radiacao_kj_m2
    mortality: pd.DataFrame,      # painel óbitos: uf, municipio_codigo, date, deaths, expected_mu, rr_total
    admissions: pd.DataFrame,     # painel internações: ... admissions, expected_mu, rr_total
    forecast: pd.DataFrame,       # painel previsão: municipio_codigo, init_date, lead_day, member, temperatura_*, ...
    municipios: pd.DataFrame,     # catálogo: municipio_codigo, municipio, uf, populacao, lat, lon
    params_by_uf: dict[str, DLNMParams],  # perfil do gerador por UF (amazon/southeast)
    analysis_code: str,           # município usado no ajuste DLNM (denso)
    *,
    temp_col: str = "temperatura_media",
    df_exposure: int = 4,
    df_lag: int = 4,
    lag_max: int = 21,
    seed: int = 42,
    out_dir: Path,
    timestamp: str | None = None,
) -> dict:
    ...
```

#### Passos internos (ordem exata)

1. **Série da cidade-demo (densa).** Filtrar `mortality` e `climate` pelo `analysis_code`,
   fazer merge por `date`, ordenar por `date`. Resultado `df_city` com colunas
   `date`, `<temp_col>`, `deaths`. Preencher NaN de temperatura pela mediana (reusar a
   ideia de `_fill_nan` de `dgp/mortality.py`). **Aviso** (log) se
   `df_city["deaths"].mean() < 3` ("ajuste DLNM pode ficar ruidoso; escolha um município
   de maior população via --analysis-municipio").

2. **Cross-basis:** `crossbasis, cb_info = make_crossbasis(df_city[temp_col].to_numpy(), df_exposure, df_lag, lag_max)`.

3. **Controles:** `controls = make_controls(df_city["date"])`.

4. **Ajuste:** `model = fit_dlnm(df_city["deaths"].astype(float), crossbasis, controls, overdispersion=True)`.

5. **Parâmetros do perfil + MMT.** `params = params_by_uf[uf_do_analysis_code]`;
   `mmt = params.mmt`; `reference = mmt`.

6. **Grades** (idênticas ao notebook 10):
   - `p01 = df_city[temp_col].quantile(0.01)`; `p995 = quantile(0.995)`; `q99 = quantile(0.99)`.
   - `exposure_grid = np.linspace(p01, p995, 70)`; `lag_grid = np.arange(lag_max + 1)`.

7. **Superfície:** `rr_surface = predict_relative_risk(model, cb_info, exposure_grid, lag_grid, reference=mmt)`
   → colunas `exposure, lag, rr, rr_lo, rr_hi`. **Salvar `rr_surface.parquet`.**

8. **Gráfico 1 (raw bins):**
   ```python
   tmp = df_city.copy()
   tmp["bin"] = pd.cut(tmp[temp_col], bins=18)
   raw_bins = (tmp.groupby("bin", observed=True)
                  .agg(temp_media=(temp_col, "mean"), obitos_medios=("deaths", "mean"))
                  .reset_index(drop=True))
   ```
   **Salvar `raw_bins.parquet`** (colunas `temp_media, obitos_medios`).

9. **Gráfico 4 (cumulativa 0-21):**
   ```python
   rr_cumulative = (rr_surface.groupby("exposure")
                    .agg(rr=("rr", "prod"), rr_lo=("rr_lo", "prod"), rr_hi=("rr_hi", "prod"))
                    .reset_index())
   ```
   **Salvar `rr_cumulative.parquet`** (colunas `exposure, rr, rr_lo, rr_hi`).

10. **Gráfico 5 (lag-resposta no calor extremo):**
    `lag_at_extreme = predict_relative_risk(model, cb_info, np.array([q99]), lag_grid, reference=mmt)`
    → manter colunas `lag, rr, rr_lo, rr_hi`. **Salvar `lag_at_extreme.parquet`.**

11. **Gráfico 6 (validação):**
    ```python
    from climasus_synth.dgp.dlnm import rr_temperature
    rr_true = rr_temperature(exposure_grid, params)   # curva verdadeira do gerador (=cumulativo de equilíbrio)
    validation = pd.DataFrame({
        "exposure": exposure_grid,
        "rr_fitted": rr_cumulative.sort_values("exposure")["rr"].to_numpy(),
        "rr_true": rr_true,
    })
    ```
    **Salvar `validation.parquet`** (colunas `exposure, rr_fitted, rr_true`).
    > Gráfico 2 (superfície) e 3 (lag 0) saem de `rr_surface.parquet` no painel; não precisam
    > de arquivo próprio. (Gráfico 3 = `rr_surface[rr_surface.lag == 0]`.)

12. **Carga atribuível:**
    `burden = attributable_burden(model, cb_info, df_city[temp_col].to_numpy(), df_city["deaths"].to_numpy(), reference=mmt, split=True)`
    → dict com `an, af, an_lo, an_hi, af_lo, af_hi, an_heat, an_cold`. Vai para `meta.json`.

13. **Resumo Explorar dados** (dos painéis multi-município, não só a cidade-demo):
    - `n_municipios`, `n_dias` (datas distintas), `date_range {start,end}`.
    - **Clima** (`describe()` por variável, arredondado): `temperatura_media`, `temperatura_max`,
      `temperatura_min`, `umidade_media`, `precipitacao_mm`, `radiacao_kj_m2` → `{mean,std,min,p25,p50,p75,max}`.
    - **SUS:** `total_obitos = mortality.deaths.sum()`, `obitos_dia_media`,
      `total_internacoes = admissions.admissions.sum()`, `internacoes_dia_media`.
    - **Sazonalidade:** média mensal de `temperatura_media` (lista de 12 valores, ordem jan..dez)
      e média mensal de `deaths` por município (média entre municípios) — para um gráfico de ciclo.
    - **Skill da previsão:** para cada `lead_day` (1..7), `sigma = std da temperatura_media
      entre os membros do ensemble` (média sobre init_date e estação). Lista `[(lead, sigma), ...]`.
    Estruturar como dict e gravar dentro de `explore_summary.json`.

14. **`meta.json`:** gravar
    ```json
    {
      "mmt": 27.0, "reference": 27.0,
      "p01": ..., "p99": ..., "p995": ..., "n_obs": <int model.nobs>, "scale": <model.scale>,
      "temp_col": "temperatura_media", "df_exposure": 4, "df_lag": 4, "lag_max": 21,
      "generator_profile": "amazon_defaults",
      "dgp_params": { ...asdict(DLNMParams)... },
      "attributable": { "an": ..., "af": ..., "an_lo": ..., "an_hi": ..., "af_lo": ..., "af_hi": ..., "an_heat": ..., "an_cold": ... },
      "analysis_municipio": { "codigo": "...", "nome": "...", "uf": "...", "populacao": ... , "obitos_dia_media": ... },
      "municipios": [ {"codigo": "...", "nome": "...", "uf": "..."} , ... ],
      "date_range": {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"},
      "seed": 42,
      "gerado_em": "<ISO8601>",
      "climasus_version": "<__version__>"
    }
    ```

15. **Escrita:** criar `out_dir` (`mkdir parents/exist_ok`), gravar os 5 parquet
    (`pandas.DataFrame.to_parquet(path, index=False)`), e os 2 JSON
    (`json.dump(..., ensure_ascii=False, indent=2)`). Retornar um dict-resumo (paths + nº linhas).

> Datas/`datetime.now(timezone.utc).isoformat()` são permitidas aqui (script normal). Use
> `--timestamp` opcional para builds determinísticos byte-a-byte.

### 2.6 `scripts/build_dlnm_artifacts.py` — CLI
Espelhar o estilo de `scripts/build_10y_panel.py` (argparse + `_build_forecast` reusado).
Argumentos:

| Flag | Tipo | Default | Função |
|---|---|---|---|
| `--uf` | nargs+ | `["AM"]` | UFs a incluir (perfil DGP por UF). |
| `--municipios` | nargs* | `None` | Códigos IBGE explícitos (sobrepõe seleção por UF). |
| `--max-municipios-per-uf` | int | `5` | Quando seleciona por UF. |
| `--start` | str | `"2014-01-01"` | Início (escala temporal). |
| `--end` | str | `"2024-12-31"` | Fim (escala temporal). |
| `--analysis-municipio` | str | `None` | Município do ajuste DLNM. Default = **maior população** entre os selecionados. |
| `--temp-col` | str | `"temperatura_media"` | Coluna de temperatura (gerador **e** ajuste). |
| `--df-exposure` / `--df-lag` / `--lag-max` | int | `4` / `4` / `21` | Hiperparâmetros DLNM. |
| `--seed` | int | `42` | Reprodutibilidade. |
| `--out` | Path | `../sacs/painel_synth/data/analysis` (resolver de forma robusta) | Destino dos artefatos. |
| `--timestamp` | str | `None` | ISO para build determinístico. |

**Fluxo do `main()`:**
1. `catalog = load_municipios()`. Resolver `muns`:
   - se `--municipios`: `catalog[catalog.municipio_codigo.astype(str).isin(codes)]`;
   - senão: concatenar `filter_by_uf(catalog, uf).head(max_municipios_per_uf)` para cada UF.
   - **Validar** não-vazio; senão `raise SystemExit` com mensagem clara.
2. `params_by_uf = {uf: _dgp_for_uf(uf) for uf in ufs_presentes}` (reusar `_dgp_for_uf` de `build_10y_panel.py`; extrair para um módulo comum se preferir, ou importar).
3. Gerar painéis (reusar a lógica de `build_10y_panel`): para cada UF, `climate_panel(codes, start, end, seed=seed+i, id_col="municipio_codigo", mean_temp=dgp.mmt+1.0)`, `simulate_mortality_panel(clim, muns_uf, dgp, temp_col=temp_col, unit_col="municipio_codigo", date_col="date", seed=seed+i)`, idem admissions; inserir coluna `uf`; concatenar. Forecast via `_build_forecast`.
   > **Importante:** passar `temp_col=temp_col` ao `simulate_mortality_panel`/`simulate_admissions_panel` para que óbitos sejam gerados da MESMA coluna usada no ajuste.
4. `analysis_code = --analysis-municipio` ou o `municipio_codigo` de maior `populacao` em `muns`.
5. `build_dlnm_artifacts(climate=..., mortality=..., admissions=..., forecast=..., municipios=muns, params_by_uf=params_by_uf, analysis_code=analysis_code, temp_col=..., df_exposure=..., df_lag=..., lag_max=..., seed=..., out_dir=Path(--out), timestamp=--timestamp)`.
6. `print(json.dumps(resumo, indent=2, ensure_ascii=False))`.

**Exemplo de execução:**
```powershell
cd C:\Users\Readone\Desktop\PROJETOS\CLIMA_SUS\climasus_synthetic_datasets
pip install -e ".[dlnm,eval]"
python scripts\build_dlnm_artifacts.py `
  --uf AM `
  --municipios 1302603 1303403 1300144 `
  --start 2014-01-01 --end 2024-12-31 `
  --analysis-municipio 1302603 `
  --seed 42 `
  --out "C:\Users\Readone\Desktop\PROJETOS\sacs\painel_synth\data\analysis"
```
(1302603 = Manaus, pop ~2 M → ~40 óbitos/dia → ajuste DLNM limpo.)

---

## 3. Contrato de saída (o que o painel espera) — NÃO MUDAR sem alinhar o Plano B

Pasta `painel_synth/data/analysis/`:

| Arquivo | Esquema (colunas / chaves) |
|---|---|
| `raw_bins.parquet` | `temp_media:float, obitos_medios:float` |
| `rr_surface.parquet` | `exposure:float, lag:float, rr:float, rr_lo:float, rr_hi:float` |
| `rr_cumulative.parquet` | `exposure:float, rr:float, rr_lo:float, rr_hi:float` |
| `lag_at_extreme.parquet` | `lag:float, rr:float, rr_lo:float, rr_hi:float` |
| `validation.parquet` | `exposure:float, rr_fitted:float, rr_true:float` |
| `meta.json` | ver §2.5.14 |
| `explore_summary.json` | ver §2.5.13 |

---

## 4. Testes (no projeto-alvo, `tests/`)

Criar `tests/test_dlnm_artifacts.py` (marcar skip se `statsmodels` ausente:
`pytest.importorskip("statsmodels")`). Casos:

1. **Esquema:** rodar `build_dlnm_artifacts` num cenário pequeno (1 município denso,
   ~3 anos) e checar que os 7 arquivos existem e têm as colunas/chaves do contrato.
2. **Validação numérica:** `validation["rr_true"]` e `validation["rr_fitted"]` têm
   correlação alta (> 0.95) e MAE pequeno (< 0.08); o `argmin` da curva cumulativa cai
   a ≤ 1,5 °C da MMT.
3. **Determinismo:** mesma seed ⇒ `rr_surface` idêntico (`pd.testing.assert_frame_equal`).
4. **Carga atribuível:** `0 <= af <= 1`, `an_heat >= 0`, `an >= an_heat - 1e-6`.

`ruff check .` e `pytest -q` devem passar.

---

## 5. Reprodutibilidade / handoff

- Os artefatos são pequenos (KB–poucos MB) e **versionados no repo do painel**
  (`painel_synth/data/analysis/`).
- Documentar no `README`/`docs` do projeto de dados: o comando, os defaults, e que
  `temperatura_media` é a coluna canônica do ajuste.
- Quando houver DLNM "real" (R `dlnm`/dados reais) no futuro, basta produzir os **mesmos
  arquivos com o mesmo esquema** — o painel não muda (contrato de drop-in).

---

## 6. Checklist de aceite (Plano A)

- [ ] `pip install -e ".[dlnm,eval]"` ok; `statsmodels`/`patsy` só no extra `dlnm`.
- [ ] `python scripts/build_dlnm_artifacts.py --uf AM --analysis-municipio 1302603 ... --out <painel>/data/analysis` gera os **7 arquivos**.
- [ ] `--start/--end` e `--municipios/--uf` realmente mudam o período e o conjunto.
- [ ] `meta.json` contém todas as chaves de §2.5.14; `explore_summary.json` as de §2.5.13.
- [ ] `tests/test_dlnm_artifacts.py` passa; `ruff` limpo.
- [ ] Validação: curva ajustada ≈ `rr_temperature` (corr > 0.95, MAE < 0.08), mínimo ≈ MMT.
