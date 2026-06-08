"""Tests for the municipality geometry loader (DuckDB + parquet backends)."""

from __future__ import annotations

import pytest

from sacs_core.geo import loader

DUCKDB_AVAILABLE = loader._duckdb_path().exists()
try:  # the duckdb wheel is part of the [geo]/[panel] extras
    import duckdb  # noqa: F401

    DUCKDB_INSTALLED = True
except ImportError:
    DUCKDB_INSTALLED = False

requires_duckdb = pytest.mark.skipif(
    not (DUCKDB_AVAILABLE and DUCKDB_INSTALLED),
    reason="painel_geo.duckdb or duckdb package not available",
)


# --------------------------------------------------------------------------- #
# Backend selection
# --------------------------------------------------------------------------- #
def test_select_backend_explicit_duckdb(monkeypatch):
    monkeypatch.setenv("SACS_GEO_BACKEND", "duckdb")
    assert loader._select_backend() == "duckdb"


def test_select_backend_explicit_parquet(monkeypatch):
    monkeypatch.setenv("SACS_GEO_BACKEND", "parquet")
    assert loader._select_backend() == "parquet"


def test_select_backend_invalid_raises(monkeypatch):
    monkeypatch.setenv("SACS_GEO_BACKEND", "mongodb")
    with pytest.raises(ValueError, match="Invalid SACS_GEO_BACKEND"):
        loader._select_backend()


def test_select_backend_auto_prefers_duckdb_when_present(monkeypatch):
    monkeypatch.delenv("SACS_GEO_BACKEND", raising=False)
    expected = "duckdb" if loader._duckdb_path().exists() else "parquet"
    assert loader._select_backend() == expected


# --------------------------------------------------------------------------- #
# DuckDB identifier guard
# --------------------------------------------------------------------------- #
def test_duckdb_table_default(monkeypatch):
    monkeypatch.delenv("SACS_GEO_DUCKDB_TABLE", raising=False)
    assert loader._duckdb_table() == "municipios"


def test_duckdb_table_rejects_injection(monkeypatch):
    monkeypatch.setenv("SACS_GEO_DUCKDB_TABLE", "municipios; DROP TABLE x")
    with pytest.raises(ValueError, match="Invalid SACS_GEO_DUCKDB_TABLE"):
        loader._duckdb_table()


# --------------------------------------------------------------------------- #
# DuckDB column contract
# --------------------------------------------------------------------------- #
def test_require_duckdb_columns_missing_raises():
    with pytest.raises(ValueError, match="missing required columns"):
        loader._require_duckdb_columns({"cod_ibge", "nome"}, {"cod_ibge", "nome", "geom"}, "municipios")


def test_require_duckdb_columns_present_ok():
    loader._require_duckdb_columns({"cod_ibge", "nome", "geom"}, {"cod_ibge", "nome", "geom"}, "municipios")


# --------------------------------------------------------------------------- #
# Parquet schema contract (S1.2)
# --------------------------------------------------------------------------- #
def test_parquet_canonical_schema():
    schema = loader._resolve_parquet_schema({"cod_ibge", "nome", "uf_sigla", "cod_uf", "cod_rgint"})
    assert schema["code"] == "cod_ibge"
    assert schema["region"] == "cod_rgint"


def test_parquet_canonical_without_region():
    schema = loader._resolve_parquet_schema({"cod_ibge", "nome", "uf_sigla", "cod_uf"})
    assert schema["region"] is None


def test_parquet_legacy_without_env_raises(monkeypatch):
    monkeypatch.delenv("SACS_GEO_LEGACY_SCHEMA", raising=False)
    names = {"CD_MUN", "NM_MUN", "SIGLA_UF", "CD_UF"}
    with pytest.raises(ValueError, match="SACS_GEO_LEGACY_SCHEMA=1"):
        loader._resolve_parquet_schema(names)


def test_parquet_legacy_with_env_ok(monkeypatch):
    monkeypatch.setenv("SACS_GEO_LEGACY_SCHEMA", "1")
    names = {"CD_MUN", "NM_MUN", "SIGLA_UF", "CD_UF", "CD_RGINT"}
    schema = loader._resolve_parquet_schema(names)
    assert schema["code"] == "CD_MUN"
    assert schema["region"] == "CD_RGINT"


def test_parquet_no_known_code_column_raises():
    with pytest.raises(ValueError, match="missing required code column"):
        loader._resolve_parquet_schema({"foo", "bar", "geometry"})


# --------------------------------------------------------------------------- #
# Shared property shape
# --------------------------------------------------------------------------- #
def test_build_properties_zfills_codes():
    props = loader._build_properties(35, "Sao Paulo", "SP", 3, None)
    assert props["municipality_code"] == "0000035"
    assert props["state_code"] == "03"
    assert "region_code" not in props


def test_build_properties_includes_region():
    props = loader._build_properties("3550308", "Sao Paulo", "SP", "35", "3501")
    assert props["region_code"] == "3501"


# --------------------------------------------------------------------------- #
# DuckDB integration (needs the real painel_geo.duckdb)
# --------------------------------------------------------------------------- #
@requires_duckdb
def test_duckdb_polygons_shape(monkeypatch):
    monkeypatch.setenv("SACS_GEO_BACKEND", "duckdb")
    fc = loader.load_municipality_polygons()
    assert fc["type"] == "FeatureCollection"
    assert len(fc["features"]) > 5000
    props = fc["features"][0]["properties"]
    assert {"municipality_code", "municipality_name", "uf", "state_code"} <= set(props)
    assert len(props["municipality_code"]) == 7
    assert fc["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}


def test_empty_codes_returns_no_features(monkeypatch):
    """An explicit empty filter matches nothing (not everything)."""
    monkeypatch.setenv("SACS_GEO_BACKEND", "duckdb")
    fc = loader.load_municipality_polygons(codes=[])
    assert fc == {"type": "FeatureCollection", "features": []}


@requires_duckdb
def test_duckdb_uf_filter(monkeypatch):
    monkeypatch.setenv("SACS_GEO_BACKEND", "duckdb")
    fc = loader.load_municipality_polygons(ufs=["RO"])
    assert fc["features"]
    assert all(f["properties"]["uf"] == "RO" for f in fc["features"])


@requires_duckdb
def test_duckdb_codes_filter(monkeypatch):
    monkeypatch.setenv("SACS_GEO_BACKEND", "duckdb")
    fc = loader.load_municipality_polygons(codes=["1302603"])  # Manaus
    assert len(fc["features"]) == 1
    assert fc["features"][0]["properties"]["municipality_code"] == "1302603"
