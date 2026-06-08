# Guia: consumir GeoParquet/DuckDB de geometrias no painel (Shiny + Plotly)

> **Público:** IA (ou dev) que vai **consumir** os artefatos de geometria gerados pelo
> `mapconv` dentro de um painel **Shiny for Python** com **Plotly**.
> **Foco:** entender como DuckDB lê o GeoParquet pronto e **evitar os "probleminhas"
> recorrentes** com municípios (mapa em branco, quadrado preenchendo tudo, lentidão).

---

## 1. O que são os artefatos

O `mapconv` produz, por nível geográfico (`municipios`, `uf`, `regioes`, `imediatas`, `intermediarias`):

- `out/<nivel>/<nivel>.parquet` — **GeoParquet enriquecido** (geometria simplificada + atributos prontos).
- `out/painel_geo.duckdb` — banco **DuckDB** consolidado, uma **tabela por nível** + view `geo_unidades` + tabela `geo_meta`.

A ideia central: **todo o trabalho pesado já foi feito offline** (ler shapefile, reprojetar para WGS84, simplificar, calcular centroide/área). O painel só faz `SELECT`. Não há processamento geográfico em runtime.

### Esquema de cada tabela/parquet

| Coluna | Tipo | Para que serve no painel |
|---|---|---|
| `cod_ibge` | VARCHAR | **chave de join** (featureidkey). 7 díg. p/ município. **Sempre string.** |
| `cod_datasus` | VARCHAR | código de 6 díg. (só municípios) p/ cruzar com SIM/SINASC/SIH. `NULL` nos outros níveis. |
| `nome` | VARCHAR | rótulo / hover. |
| `uf_sigla`, `cod_uf`, `cod_rgint` | VARCHAR | hierarquia (filtrar por estado/região). |
| `centroid_lon/lat` | DOUBLE | centro geométrico. |
| `ponto_rep_lon/lat` | DOUBLE | ponto **dentro** do polígono (rótulo, marcador). |
| `area_km2` | DOUBLE | densidade, normalização (`valor / area_km2`). |
| `bbox_minx/miny/maxx/maxy` | DOUBLE | zoom-to-feature. |
| `n_vertices` | INTEGER | diagnóstico de complexidade. |
| `geom` | GEOMETRY | geometria simplificada (EPSG:4326). Vira GeoJSON via `ST_AsGeoJSON`. |

---

## 2. Como o DuckDB lê o GeoParquet (o que você precisa saber)

1. **GeoParquet** = Parquet + metadados geo: a geometria é gravada como **WKB** + o CRS no schema do arquivo.
2. **Auto-conversão (DuckDB ≥ 1.1):** com a extensão `spatial` carregada, o `read_parquet` **converte automaticamente** a coluna de geometria para o tipo `GEOMETRY` — inclusive preservando o CRS (`GEOMETRY('EPSG:4326')`).
   - **Implicação:** você **não** precisa de `ST_GeomFromWKB`. Chamar `ST_GeomFromWKB(geom)` numa coluna que **já é** `GEOMETRY` dá `Binder Error`.
3. Você pode consultar o parquet **direto**, sem montar tabela:
   ```sql
   INSTALL spatial; LOAD spatial;
   SELECT cod_ibge, nome, ST_AsGeoJSON(geom) AS gj
   FROM read_parquet('out/municipios/municipios.parquet');
   ```
   ou usar a tabela já pronta no `.duckdb`:
   ```sql
   SELECT cod_ibge, nome, ST_AsGeoJSON(geom) AS gj FROM municipios;
   ```
4. **Conexão no app:** abra o banco em **read-only** e carregue `spatial` uma vez por sessão.
   ```python
   con = duckdb.connect("data/painel_geo.duckdb", read_only=True)
   con.execute("LOAD spatial")   # 'spatial' já foi instalada quando o banco foi montado
   ```

---

## 3. Receita CORRETA do coroplético (Plotly)

> **A regra de ouro:** para polígonos vindos de GeoJSON, **use o renderer MapLibre**
> (`px.choropleth_map`), **nunca** o renderer geográfico d3 (`px.choropleth` /
> `go.Choropleth`). Ver §4 o porquê.

```python
import json
import duckdb
import plotly.express as px

con = duckdb.connect("data/painel_geo.duckdb", read_only=True)
con.execute("LOAD spatial")

# 1) Geometria como GeoJSON + os atributos, direto do banco.
#    (Aqui dá pra JÁ FAZER O JOIN com seus indicadores no SQL — ver §6.)
df = con.execute("""
    SELECT cod_ibge, nome, ST_AsGeoJSON(geom) AS gj
    FROM municipios
    ORDER BY cod_ibge
""").df()

# 2) Monta o FeatureCollection. 'id' e properties.cod_ibge são STRING.
features = [
    {
        "type": "Feature",
        "id": r.cod_ibge,
        "properties": {"cod_ibge": r.cod_ibge, "nome": r.nome},
        "geometry": json.loads(r.gj),
    }
    for r in df.itertuples(index=False)
]
fc = {"type": "FeatureCollection", "features": features}

# 3) DataFrame dos valores a colorir. locations DEVE ser string e casar com cod_ibge.
plot_df = df[["cod_ibge", "nome"]].copy()
plot_df["valor"] = ...   # seu indicador, 1 linha por cod_ibge

# 4) Renderer MapLibre. white-bg = sem tiles (funciona offline).
fig = px.choropleth_map(
    plot_df,
    geojson=fc,
    locations="cod_ibge",
    featureidkey="properties.cod_ibge",
    color="valor",
    hover_name="nome",
    center={"lat": -14.0, "lon": -53.0},
    zoom=3.0,
    opacity=0.85,
    map_style="white-bg",
)
fig.update_layout(margin={"r": 0, "t": 0, "l": 0, "b": 0})
```

> Plotly < 5.24 não tem `choropleth_map`; use `px.choropleth_mapbox(..., mapbox_style="white-bg")`.
> Ambos são MapLibre/Mapbox e resolvem o problema de winding.

---

## 4. Os "probleminhas" — tabela de diagnóstico

| Sintoma | Causa provável | Correção |
|---|---|---|
| **Quadrado/área toda preenchida de uma cor**, às vezes com um furo | Renderer **d3** (`px.choropleth` / `go.Choropleth`) invertendo o *winding* dos anéis → pinta o **complemento** do polígono | Trocar para `px.choropleth_map` (MapLibre). Ele preenche pelo próprio polígono e **independe do winding**. |
| **Mapa em branco / tudo cinza**, sem erro | **Join falhou**: `locations` (dados) não casa com `featureidkey` (geometria) | Garantir que **ambos são string**; ver mismatch IBGE-7 × DATASUS-6 abaixo |
| **Só alguns municípios coloridos** | Parte dos códigos não casa | Normalizar tipos dos dois lados; conferir zeros à esquerda e `"3304557.0"` |
| **Lento / trava** ao desenhar municípios | 5.573 polígonos reconstruídos **a cada ciclo reativo** | **Cachear** o FeatureCollection (`@reactive.calc`); usar a geometria **simplificada** (já é); filtrar por UF quando possível |
| `Binder Error: ST_GeomFromWKB(GEOMETRY...)` | A geometria do parquet **já vem como GEOMETRY** (auto-conversão) | Não chamar `ST_GeomFromWKB`; usar `geom` direto e `ST_AsGeoJSON(geom)` |
| **Código com `.0`** (`"3304557.0"`) não casa | Em algum ponto o código virou `float` e depois `str` | Manter `cod_ibge` **sempre VARCHAR**; se vier de número, `str(int(x))` |
| **Zeros à esquerda sumiram** | Código lido como `int` (ex. UF `"11"` virou `11`) | Nunca `astype(int)` em código geográfico; tratar como texto sempre |

### O erro silencioso nº 1 com municípios: IBGE-7 × DATASUS-6

- A **geometria** usa `cod_ibge` de **7 dígitos** (ex. `3304557`).
- Dados do **DATASUS** (SIM, SINASC, SIH) usam **6 dígitos** (`330455`), sem o dígito verificador.
- Se você juntar `locations` de 6 díg. com `featureidkey` de 7 díg., **nenhum** município casa → mapa em branco, **sem erro**.

**Soluções:**
- Junte pela coluna certa: a tabela já traz `cod_datasus` (6 díg.). Use-a quando seus dados forem DATASUS.
- Ou converta no SQL/Python: `cod_ibge[:6]` (IBGE-7 → DATASUS-6).
- Decida **um** padrão de chave e padronize os dois lados antes do join.

---

## 5. Padrão recomendado num app Shiny for Python

Pontos-chave: **uma** conexão por sessão, **geometria carregada uma vez** (cara), e o
**valor reativo** entrando só na hora de colorir.

```python
import json
import duckdb
import plotly.express as px
from shiny import App, reactive, ui
from shinywidgets import output_widget, render_widget

DB = "data/painel_geo.duckdb"

def conectar():
    con = duckdb.connect(DB, read_only=True)
    con.execute("LOAD spatial")
    return con

# Geometria é CARA: monta o FeatureCollection UMA vez (cacheado), não a cada render.
@reactive.calc
def municipios_fc():
    con = conectar()
    df = con.execute("""
        SELECT cod_ibge, nome, ST_AsGeoJSON(geom) AS gj
        FROM municipios ORDER BY cod_ibge
    """).df()
    con.close()
    feats = [
        {"type": "Feature", "id": r.cod_ibge,
         "properties": {"cod_ibge": r.cod_ibge, "nome": r.nome},
         "geometry": json.loads(r.gj)}
        for r in df.itertuples(index=False)
    ]
    return {"type": "FeatureCollection", "features": feats}, df[["cod_ibge", "nome"]]

@render_widget
def mapa():
    fc, base = municipios_fc()
    dados = base.copy()
    dados["valor"] = ...  # seu indicador reativo, 1 linha por cod_ibge (string!)
    fig = px.choropleth_map(
        dados, geojson=fc, locations="cod_ibge",
        featureidkey="properties.cod_ibge", color="valor", hover_name="nome",
        center={"lat": -14, "lon": -53}, zoom=3, opacity=0.85, map_style="white-bg",
    )
    fig.update_layout(margin=dict(r=0, t=0, l=0, b=0))
    return fig
```

**Por que assim:**
- `@reactive.calc` memoiza o FeatureCollection: o JSON pesado dos municípios é montado **uma vez**, não a cada mudança de filtro.
- A conexão é read-only → vários reads concorrentes sem problema; feche a conexão depois da query, ou mantenha uma por sessão.
- O indicador (`valor`) é o único que muda por interação — barato.

### Dica de performance para municípios

5.573 polígonos é pesado para o navegador. Se ficar lento:
- **Filtre por UF**: `... FROM municipios WHERE uf_sigla = 'SP'` e centre/zoome na UF (use `bbox_*` ou `geo_meta`).
- Comece a visão nacional por **UF/região** (mais leve) e só desça a município quando o usuário focar um estado.
- Não recarregue a geometria por ciclo — cacheie (acima).

---

## 6. Join de indicadores no próprio DuckDB (recomendado)

Em vez de juntar no pandas, empurre o join para o SQL — o Plotly recebe um `df` já pronto:

```sql
-- supondo seus dados num parquet/CSV/tabela 'indicadores(cod_mun, valor)'
SELECT m.cod_ibge, m.nome, i.valor, ST_AsGeoJSON(m.geom) AS gj
FROM municipios m
LEFT JOIN read_parquet('data/indicadores.parquet') i
  ON m.cod_ibge = CAST(i.cod_mun AS VARCHAR)     -- garanta string dos dois lados!
ORDER BY m.cod_ibge;
```

- `LEFT JOIN` mantém todos os municípios (os sem dado ficam `valor = NULL` → cinza no mapa).
- Cuide do **tipo** (`CAST(... AS VARCHAR)`) e do **comprimento** do código (IBGE-7 vs DATASUS-6) — ver §4.
- Geometria + valor saem na mesma query: menos código, menos chance de desalinhar.

---

## 7. Checklist rápido (antes de culpar o Plotly)

- [ ] Usei `px.choropleth_map` (MapLibre), **não** `px.choropleth` (d3)?
- [ ] `locations` e `featureidkey` são **string** dos dois lados?
- [ ] Sem `.0`, sem perda de zero à esquerda nos códigos?
- [ ] Meus dados são IBGE-7 ou DATASUS-6? Estou juntando na coluna certa (`cod_ibge` vs `cod_datasus`)?
- [ ] `featureidkey="properties.cod_ibge"` bate com a propriedade que pus no Feature?
- [ ] O FeatureCollection está **cacheado** (não remontado por ciclo reativo)?
- [ ] Conexão DuckDB em `read_only=True` e `LOAD spatial` feito?
- [ ] Não estou chamando `ST_GeomFromWKB` numa coluna que já é `GEOMETRY`?

---

## 8. Referências

- DuckDB Spatial — visão geral: <https://duckdb.org/docs/stable/core_extensions/spatial/overview>
- Índice R-Tree: <https://duckdb.org/docs/stable/core_extensions/spatial/r-tree_indexes>
- DuckDB 1.1.0 (auto-conversão de GeoParquet): <https://duckdb.org/2024/09/09/announcing-duckdb-110>
- Plotly `choropleth_map` (MapLibre): <https://plotly.com/python/maplibre-layers/>
- Geração dos artefatos: `map_shape_convert` → `docs/PLANO-duckdb-geometrias.md`
