from __future__ import annotations

import json
from pathlib import Path

import pytest

from sacs_core.analysis import store

duckdb = pytest.importorskip("duckdb")


def _write_v2(base: Path) -> None:
    v2 = base / "v2"
    v2.mkdir(parents=True)
    (v2 / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "analysis_v2",
                "date_range": {"start": "2020-01-01", "end": "2020-01-31"},
                "default_municipality_code": "1100205",
                "sources": ["IBGE", "DataSUS"],
            }
        ),
        encoding="utf-8",
    )
    con = duckdb.connect(str(v2 / "analysis.duckdb"))
    try:
        con.execute(
            """
            CREATE TABLE municipalities AS
            SELECT * FROM (
                VALUES
                ('1100205', 'Porto Velho', 'RO', 11, true, -8.8, -63.9, 500000, true, true, 'fit', true, 29.0, 23.0, 35.0, 36.0, 12.5, 29.0, 42.0, 2),
                ('1302603', 'Manaus', 'AM', 13, true, -3.1, -60.0, 2300000, false, true, 'fit', true, 28.5, 22.0, 34.5, 35.8, 55.0, 28.5, 43.0, 1)
            ) AS t(
                municipio_codigo, municipio_nome, uf, uf_codigo, is_capital, lat, lon,
                population, is_default, has_dlnm, dlnm_method, dlnm_fit_ok, mmt, p01,
                p99, p995, mean_daily_deaths, mean_temperature, mean_heat_index,
                max_severity_rank
            )
            """
        )
        con.execute(
            """
            CREATE TABLE explore_overview AS
            SELECT * FROM (
                VALUES
                ('municipality', '1100205', 'Porto Velho', '2020-01-01', '2020-01-31', 31, 1, 100, 20.0, 80, 16.0, 29.0, 41.0, 6.0, 2),
                ('uf', 'RO', 'RO', '2020-01-01', '2020-01-31', 31, 1, 100, 20.0, 80, 16.0, 29.0, 41.0, 6.0, 2),
                ('all', 'all', 'Todos', '2020-01-01', '2020-01-31', 31, 2, 180, 36.0, 120, 24.0, 29.0, 41.0, 6.0, 2)
            ) AS t(scope_type, scope_id, scope_label, date_start, date_end, n_days,
                   n_municipalities, total_deaths, mean_daily_deaths,
                   total_admissions, mean_daily_admissions, temperature_mean,
                   heat_index_mean, excess_mort_pct_mean, max_severity_rank)
            """
        )
        con.execute(
            """
            CREATE TABLE climate_summary AS
            SELECT * FROM (
                VALUES ('municipality', '1100205', 'Porto Velho', 'temperature_mean', 'Temperatura media', 29.0, 1.0, 25.0, 26.0, 29.0, 34.0, 35.0)
            ) AS t(scope_type, scope_id, scope_label, variable, variable_label, mean, std, min, p05, p50, p95, max)
            """
        )
        con.execute(
            """
            CREATE TABLE seasonality AS
            SELECT * FROM (
                VALUES ('municipality', '1100205', 'Porto Velho', 1, 28.0, 39.0, 10.0, 8.0, 5.0),
                       ('municipality', '1100205', 'Porto Velho', 2, 29.0, 40.0, 11.0, 9.0, 6.0)
            ) AS t(scope_type, scope_id, scope_label, month, temperature_mean,
                   heat_index_mean, deaths_mean, admissions_mean, excess_mort_pct_mean)
            """
        )
        con.execute(
            """
            CREATE TABLE forecast_temperature_7d AS
            SELECT * FROM (
                VALUES ('2026-06-01', 'RO', '1100205', 1, 1, TIMESTAMP '2026-06-02', 29.0, 28.0, 30.0),
                       ('2026-06-01', 'RO', '1100205', 2, 2, TIMESTAMP '2026-06-03', 30.0, 28.5, 31.5)
            ) AS t(generated_at, uf, municipio_codigo, lead_day, horizon, date,
                   temp_mean, temp_lo, temp_hi)
            """
        )
        con.execute(
            """
            CREATE TABLE forecast_heat_excess_7d AS
            SELECT * FROM (
                VALUES ('2026-06-01', 'RO', '1100205', 1, 1, TIMESTAMP '2026-06-02', 41.0, 39.0, 43.0, 6.6, 4.0, 8.0, 'Aviso', 2, '#EF6C00'),
                       ('2026-06-01', 'RO', '1100205', 2, 2, TIMESTAMP '2026-06-03', 40.0, 38.0, 42.0, 4.1, 2.0, 6.0, 'Normal', 0, '#2e7d32')
            ) AS t(generated_at, uf, municipio_codigo, lead_day, horizon, date,
                   heat_index_mean, heat_index_lo, heat_index_hi, excess_mort_pct_mean,
                   excess_mort_pct_lo, excess_mort_pct_hi, severity_label,
                   severity_rank, severity_hex)
            """
        )
        con.execute(
            """
            CREATE TABLE attributable AS
            SELECT * FROM (
                VALUES ('1100205', 100.0, 10.0, 8.0, 12.0, 0.10, 0.08, 0.12, 7.0, 3.0, 29.0)
            ) AS t(municipio_codigo, observed_deaths, attributable_deaths,
                   attributable_deaths_lo, attributable_deaths_hi,
                   attributable_fraction, attributable_fraction_lo,
                   attributable_fraction_hi, heat_attributable_deaths,
                   cold_attributable_deaths, reference_temperature)
            """
        )
        con.execute(
            """
            CREATE TABLE home_snapshot AS
            SELECT * FROM (
                VALUES
                ('2026-06-01', 1, 1, TIMESTAMP '2026-06-02', 'RO', '1100205', 'Porto Velho', 500000, -8.8, -63.9, 31.0, 41.0, 39.0, 10.0, 1, 6.6, 'AVISO', 'Aviso', 2, '#EF6C00'),
                ('2026-06-01', 2, 2, TIMESTAMP '2026-06-03', 'RO', '1100205', 'Porto Velho', 500000, -8.8, -63.9, 30.0, 40.0, 39.0, 10.0, 2, 4.1, 'NORMAL', 'Normal', 0, '#2e7d32'),
                ('2026-06-01', 1, 1, TIMESTAMP '2026-06-02', 'AM', '1302603', 'Manaus', 2300000, -3.1, -60.0, 29.0, 39.0, 38.0, 5.0, 0, 3.1, 'NORMAL', 'Normal', 0, '#2e7d32')
            ) AS t(generated_at, horizon, lead_day, forecast_date, uf, municipio_codigo,
                   municipality_name, population, lat, lon, temperature_mean,
                   heat_index, threshold_heat_index, threshold_pct, consecutive_days,
                   excess_mort_pct, severity_level, severity_label, severity_rank, severity_hex)
            """
        )
        con.execute(
            """
            CREATE TABLE home_top_municipalities AS
            SELECT
                generated_at,
                horizon,
                row_number() OVER (ORDER BY severity_rank DESC, excess_mort_pct DESC) AS rank,
                row_number() OVER (PARTITION BY uf ORDER BY severity_rank DESC, excess_mort_pct DESC) AS rank_in_uf,
                uf,
                municipio_codigo,
                municipality_name,
                severity_label,
                severity_rank,
                severity_hex,
                temperature_mean,
                heat_index,
                excess_mort_pct,
                consecutive_days
            FROM home_snapshot
            """
        )
        con.execute(
            """
            CREATE TABLE hhws_metrics AS
            SELECT * FROM (
                VALUES ('municipality', '1100205', 'Porto Velho', 20, 9, 1, 8, 2, 0.9, 0.8, 0.7, 0.6, 0.5)
            ) AS t(scope_type, scope_id, scope_label, n_obs, tp, fp, tn, fn,
                   sensitivity, specificity, ppv, npv, pss)
            """
        )
        for table in [
            "dlnm_raw_bins",
            "dlnm_rr_surface",
            "dlnm_rr_cumulative",
            "dlnm_lag_at_extreme",
            "dlnm_validation",
        ]:
            if table == "dlnm_raw_bins":
                con.execute(
                    f"""
                    CREATE TABLE {table} AS
                    SELECT * FROM (VALUES ('1100205', 28.0, 10.0))
                    AS t(municipio_codigo, temp_media, obitos_medios)
                    """
                )
            elif table == "dlnm_rr_surface":
                con.execute(
                    f"""
                    CREATE TABLE {table} AS
                    SELECT * FROM (
                        VALUES ('1100205', 28.0, 0, 1.0, 0.9, 1.1),
                               ('1100205', 29.0, 1, 1.1, 1.0, 1.2)
                    ) AS t(municipio_codigo, exposure, lag, rr, rr_lo, rr_hi)
                    """
                )
            elif table == "dlnm_validation":
                con.execute(
                    f"""
                    CREATE TABLE {table} AS
                    SELECT * FROM (VALUES ('1100205', 28.0, 1.0, 1.0))
                    AS t(municipio_codigo, exposure, rr_fitted, rr_true)
                    """
                )
            elif table == "dlnm_lag_at_extreme":
                con.execute(
                    f"""
                    CREATE TABLE {table} AS
                    SELECT * FROM (VALUES ('1100205', 0, 1.0, 0.9, 1.1))
                    AS t(municipio_codigo, lag, rr, rr_lo, rr_hi)
                    """
                )
            else:
                con.execute(
                    f"""
                    CREATE TABLE {table} AS
                    SELECT * FROM (VALUES ('1100205', 28.0, 1.0, 0.9, 1.1))
                    AS t(municipio_codigo, exposure, rr, rr_lo, rr_hi)
                    """
                )
    finally:
        con.close()


def test_store_detects_v2_and_reads_real_schema_queries(tmp_path, monkeypatch):
    analysis_dir = tmp_path / "analysis"
    _write_v2(analysis_dir)
    monkeypatch.setenv("SACS_ANALYSIS_DIR", str(analysis_dir))
    store.clear_store_cache()

    assert store.data_mode() == "v2"
    assert len(store.municipalities()) == 2
    assert store.default_municipality_code("RO") == "1100205"
    assert store.available_ufs() == ["AM", "RO"]

    explore = store.explore_summary("municipality", "1100205")
    assert explore["sus"]["total_obitos"] == 100
    assert explore["clima"]["temperature_mean"]["p05"] == 26.0
    assert len(explore["forecast_temperature"]) == 2
    assert len(explore["forecast_heat_excess"]) == 2
    assert explore["max_severity"]["severity_label"] == "Aviso"

    meta = store.analysis_meta("1100205")
    assert meta["analysis_municipio"]["nome"] == "Porto Velho"
    assert meta["analysis_municipio"]["populacao"] == 500000
    assert meta["attributable"]["an"] == 10.0

    assert store.dlnm_raw_bins("1100205").iloc[0]["temp_media"] == 28.0
    assert store.home_color_payload(1) == {"1100205": "#EF6C00", "1302603": "#2e7d32"}
    assert store.home_summary(1)["alerts"] == 1
    assert not store.home_top_municipalities(1).empty
    alerts = store.home_table_alerts("RO")
    assert alerts.iloc[0]["Alerta"] == "Aviso"
    assert "02/06/2026" in alerts.iloc[0]["Dias"]
    assert store.hhws_metrics("municipality", "1100205")["tp"] == 9


def test_store_falls_back_without_v2(tmp_path, monkeypatch):
    monkeypatch.setenv("SACS_ANALYSIS_DIR", str(tmp_path / "missing"))
    store.clear_store_cache()

    assert store.data_mode() == "missing"
    assert store.home_color_payload(1) is None
    assert store.home_table(1).empty
    assert store.home_table_alerts().empty
