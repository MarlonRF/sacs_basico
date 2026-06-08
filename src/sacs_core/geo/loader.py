"""Runtime municipality geometry loading helpers.

The panel draws municipality polygons. Two backends produce the same FeatureCollection
shape so callers stay backend-agnostic:

- ``duckdb`` (default when ``data/painel_geo.duckdb`` exists): reads the canonical
  ``mapconv`` schema (``cod_ibge``, ``nome``, ``uf_sigla``, ``cod_uf``, ``cod_rgint``,
  ``geom``) and serialises geometry with ``ST_AsGeoJSON``. Filtering by UF/code is pushed
  into SQL so only the polygons that will be drawn are materialised — see
  ``guia-geoparquet-duckdb-plotly.md``.
- ``parquet`` (legacy fallback): reads ``data/municipios.parquet`` (GeoParquet with WKB).
  The canonical column names are required; the legacy IBGE schema (``CD_MUN`` ...) is only
  accepted with ``SACS_GEO_LEGACY_SCHEMA=1``, otherwise a clear ``ValueError`` is raised.

Backend is auto (DuckDB if its file is present, else parquet); force with
``SACS_GEO_BACKEND=duckdb|parquet``.
"""

from __future__ import annotations

import json
import os
import re
import warnings
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from shapely import from_wkb

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MUNICIPIOS_PARQUET = PROJECT_ROOT / "data" / "municipios.parquet"
DEFAULT_GEO_DUCKDB = PROJECT_ROOT / "data" / "painel_geo.duckdb"
DEFAULT_DUCKDB_TABLE = "municipios"

# Canonical schema (mapconv / guia-geoparquet-duckdb-plotly.md).
_CANONICAL_CODE_COL = "cod_ibge"
_CANONICAL_NAME_COL = "nome"
_CANONICAL_UF_COL = "uf_sigla"
_CANONICAL_STATE_COL = "cod_uf"
_CANONICAL_REGION_COL = "cod_rgint"

# Legacy schema (original IBGE shapefiles), parquet backend only, opt-in.
_LEGACY_CODE_COL = "CD_MUN"
_LEGACY_NAME_COL = "NM_MUN"
_LEGACY_UF_COL = "SIGLA_UF"
_LEGACY_STATE_COL = "CD_UF"
_LEGACY_REGION_COL = "CD_RGINT"

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def load_municipality_polygons(
    ufs: Iterable[str] | None = None,
    codes: Iterable[str] | None = None,
    simplify: float = 0.0,
) -> dict[str, Any]:
    """Return municipality polygons as a GeoJSON FeatureCollection.

    ``ufs`` filters by state sigla; ``codes`` filters by 7-digit ``cod_ibge``. Both are
    optional; combining them keeps only municipalities matching both. ``simplify`` (>0)
    applies Douglas-Peucker simplification in degrees at load time — leave at 0 when the
    source geometry is already simplified. Results are cached per (filter, simplify).
    """
    uf_key = tuple(sorted({uf.upper() for uf in ufs})) if ufs is not None else None
    code_key = tuple(sorted({str(c).zfill(7) for c in codes})) if codes is not None else None
    tol = float(simplify) if simplify and simplify > 0 else 0.0
    if _select_backend() == "duckdb":
        return _polygons_duckdb(uf_key, code_key, tol)
    return _polygons_parquet(uf_key, code_key, tol)


# --------------------------------------------------------------------------- #
# Backend dispatch
# --------------------------------------------------------------------------- #
def _select_backend() -> str:
    explicit = os.environ.get("SACS_GEO_BACKEND")
    if explicit:
        backend = explicit.strip().lower()
        if backend not in {"duckdb", "parquet"}:
            raise ValueError(
                f"Invalid SACS_GEO_BACKEND={explicit!r}. Expected 'duckdb' or 'parquet'."
            )
        return backend
    return "duckdb" if _duckdb_path().exists() else "parquet"


# --------------------------------------------------------------------------- #
# Shared property shape
# --------------------------------------------------------------------------- #
def _build_properties(
    code: Any,
    name: Any,
    uf: Any,
    state: Any,
    region: Any | None,
) -> dict[str, Any]:
    properties = {
        "municipality_code": str(code).zfill(7),
        "municipality_name": name,
        "uf": uf,
        "state_code": str(state).zfill(2),
    }
    if region is not None:
        properties["region_code"] = region
    return properties


# --------------------------------------------------------------------------- #
# DuckDB backend
# --------------------------------------------------------------------------- #
def _duckdb_path() -> Path:
    return Path(os.environ.get("SACS_GEO_DUCKDB", DEFAULT_GEO_DUCKDB))


def _duckdb_table() -> str:
    table = os.environ.get("SACS_GEO_DUCKDB_TABLE", DEFAULT_DUCKDB_TABLE)
    if not _IDENTIFIER_RE.match(table):
        raise ValueError(f"Invalid SACS_GEO_DUCKDB_TABLE={table!r}; expected a simple identifier.")
    return table


def _connect_duckdb() -> Any:
    import duckdb

    path = _duckdb_path()
    if not path.exists():
        raise FileNotFoundError(
            f"Geo DuckDB not found: {path}. Set SACS_GEO_DUCKDB, provide "
            "data/painel_geo.duckdb, or set SACS_GEO_BACKEND=parquet."
        )
    con = duckdb.connect(str(path), read_only=True)
    try:
        con.execute("LOAD spatial")
    except duckdb.Error:
        con.execute("INSTALL spatial")
        con.execute("LOAD spatial")
    return con


def _duckdb_columns(con: Any, table: str) -> set[str]:
    return {row[1] for row in con.execute(f"PRAGMA table_info('{table}')").fetchall()}


def _require_duckdb_columns(available: set[str], required: set[str], table: str) -> None:
    missing = required - available
    if missing:
        raise ValueError(
            f"DuckDB table '{table}' missing required columns {sorted(missing)}. "
            f"Columns found: {sorted(available)}. Expected the canonical mapconv schema "
            f"(cod_ibge, nome, uf_sigla, cod_uf, geom)."
        )


def _empty_collection() -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": []}


@lru_cache(maxsize=8)
def _polygons_duckdb(
    uf_key: tuple[str, ...] | None,
    code_key: tuple[str, ...] | None,
    simplify: float = 0.0,
) -> dict[str, Any]:
    # An explicit but empty filter means "match nothing" (not "match everything").
    if uf_key == () or code_key == ():
        return _empty_collection()
    con = _connect_duckdb()
    try:
        table = _duckdb_table()
        available = _duckdb_columns(con, table)
        _require_duckdb_columns(
            available,
            {_CANONICAL_CODE_COL, _CANONICAL_NAME_COL, _CANONICAL_UF_COL, _CANONICAL_STATE_COL, "geom"},
            table,
        )
        region_expr = _CANONICAL_REGION_COL if _CANONICAL_REGION_COL in available else "NULL"
        geom_expr = f"ST_Simplify(geom, {float(simplify)})" if simplify > 0 else "geom"

        where: list[str] = []
        params: list[Any] = []
        if uf_key:
            where.append(f"{_CANONICAL_UF_COL} IN ({', '.join('?' * len(uf_key))})")
            params.extend(uf_key)
        if code_key:
            where.append(f"{_CANONICAL_CODE_COL} IN ({', '.join('?' * len(code_key))})")
            params.extend(code_key)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""

        rows = con.execute(
            f"SELECT {_CANONICAL_CODE_COL}, {_CANONICAL_NAME_COL}, {_CANONICAL_UF_COL}, "
            f"{_CANONICAL_STATE_COL}, {region_expr} AS region, ST_AsGeoJSON({geom_expr}) AS gj "
            f"FROM {table} {where_sql} ORDER BY {_CANONICAL_CODE_COL}",
            params,
        ).fetchall()
    finally:
        con.close()

    features = []
    for code, name, uf, state, region, gj in rows:
        if gj is None:
            warnings.warn(f"Missing geometry for municipality {code}, skipping.", stacklevel=2)
            continue
        features.append(
            {
                "type": "Feature",
                "properties": _build_properties(code, name, uf, state, region),
                "geometry": json.loads(gj),
            }
        )
    return {"type": "FeatureCollection", "features": features}


# --------------------------------------------------------------------------- #
# Parquet backend (legacy fallback, S1.2 schema contract)
# --------------------------------------------------------------------------- #
def _resolve_parquet_schema(names: set[str]) -> dict[str, str | None]:
    """Resolve the parquet column mapping.

    Canonical schema (``cod_ibge`` ...) takes priority. The legacy IBGE schema
    (``CD_MUN`` ...) is only accepted with ``SACS_GEO_LEGACY_SCHEMA=1``. Otherwise a
    ``ValueError`` is raised so a schema mismatch fails loudly instead of dropping rows.
    """
    if _CANONICAL_CODE_COL in names:
        return {
            "code": _CANONICAL_CODE_COL,
            "name": _CANONICAL_NAME_COL,
            "uf": _CANONICAL_UF_COL,
            "state": _CANONICAL_STATE_COL,
            "region": _CANONICAL_REGION_COL if _CANONICAL_REGION_COL in names else None,
        }
    if _LEGACY_CODE_COL in names:
        if not os.environ.get("SACS_GEO_LEGACY_SCHEMA"):
            raise ValueError(
                f"Municipality parquet uses the legacy schema (found '{_LEGACY_CODE_COL}' but "
                f"canonical '{_CANONICAL_CODE_COL}' is missing). Set SACS_GEO_LEGACY_SCHEMA=1 to "
                "allow it, or regenerate the parquet with mapconv using the canonical schema."
            )
        return {
            "code": _LEGACY_CODE_COL,
            "name": _LEGACY_NAME_COL,
            "uf": _LEGACY_UF_COL,
            "state": _LEGACY_STATE_COL,
            "region": _LEGACY_REGION_COL if _LEGACY_REGION_COL in names else None,
        }
    raise ValueError(
        f"Municipality parquet missing required code column. Expected '{_CANONICAL_CODE_COL}' "
        f"(canonical) or '{_LEGACY_CODE_COL}' (legacy). Columns found: {sorted(names)}"
    )


@lru_cache(maxsize=8)
def _polygons_parquet(
    uf_key: tuple[str, ...] | None,
    code_key: tuple[str, ...] | None,
    simplify: float = 0.0,
) -> dict[str, Any]:
    if uf_key == () or code_key == ():
        return _empty_collection()
    table = _read_municipality_table()
    names = set(table.schema.names)
    schema = _resolve_parquet_schema(names)
    if "geometry" not in names:
        raise ValueError("Municipality parquet must include a geometry WKB column.")

    uf_set = set(uf_key) if uf_key else None
    code_set = set(code_key) if code_key else None

    features = []
    for row in table.to_pylist():
        if uf_set is not None and str(row[schema["uf"]]).upper() not in uf_set:
            continue
        if code_set is not None and str(row[schema["code"]]).zfill(7) not in code_set:
            continue
        geometry = row["geometry"]
        if geometry is None:
            warnings.warn(
                f"Missing geometry for municipality {row.get(schema['code'])}, skipping.",
                stacklevel=2,
            )
            continue
        geom_obj = from_wkb(geometry)
        if simplify > 0:
            geom_obj = geom_obj.simplify(simplify)
        features.append(
            {
                "type": "Feature",
                "properties": _properties(row, schema),
                "geometry": geom_obj.__geo_interface__,
            }
        )
    return {"type": "FeatureCollection", "features": features}


def _read_municipality_table() -> Any:
    parquet_path = Path(os.environ.get("SACS_MUNICIPIOS_PARQUET", DEFAULT_MUNICIPIOS_PARQUET))
    if not parquet_path.exists():
        raise FileNotFoundError(
            f"Municipality parquet not found: {parquet_path}. "
            "Set SACS_MUNICIPIOS_PARQUET or provide data/municipios.parquet."
        )
    return pq.read_table(parquet_path)


def _properties(row: dict[str, Any], schema: dict[str, str | None]) -> dict[str, Any]:
    region_col = schema["region"]
    region = row[region_col] if region_col else None
    return _build_properties(
        row[schema["code"]],
        row[schema["name"]],
        row[schema["uf"]],
        row[schema["state"]],
        region,
    )
