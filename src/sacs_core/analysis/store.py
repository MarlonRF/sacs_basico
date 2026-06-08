"""Fast access layer for panel-ready analysis artifacts.

The panel can run in two modes:
- v2: reads precomputed tables from ``data/analysis/v2/analysis.duckdb``.
- v1: falls back to the current parquet/JSON artifacts in ``data/analysis``.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from sacs_core.analysis import artifacts

V2_MANIFEST = "manifest.json"
V2_DUCKDB = "analysis.duckdb"
SEVERITY_BY_RANK = {
    0: ("Normal", "#2e7d32"),
    1: ("Atenção", "#f9a825"),
    2: ("Aviso", "#ef6c00"),
    3: ("Alerta", "#dc2626"),
    4: ("Emergência", "#b91c1c"),
}


def v2_dir() -> Path:
    configured = os.environ.get("SACS_ANALYSIS_V2_DIR")
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else artifacts.PROJECT_ROOT / path
    return artifacts.analysis_dir() / "v2"


def v2_manifest_path() -> Path:
    return v2_dir() / V2_MANIFEST


def get_v2_duckdb_url() -> str | None:
    return os.environ.get("SACS_ANALYSIS_DUCKDB_URL")


def v2_duckdb_path() -> Path:
    return v2_dir() / V2_DUCKDB


@lru_cache(maxsize=1)
def has_v2() -> bool:
    if get_v2_duckdb_url():
        return True
    return v2_manifest_path().exists() and v2_duckdb_path().exists()


def data_mode() -> str:
    if has_v2():
        return "v2"
    if artifacts.artifacts_available():
        return "v1"
    return "missing"


@lru_cache(maxsize=1)
def manifest() -> dict[str, Any] | None:
    path = v2_manifest_path()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame()


def _query_df(sql: str, params: tuple[Any, ...] = ()) -> pd.DataFrame:
    if not has_v2():
        return _empty_df()
    try:
        import duckdb

        url = get_v2_duckdb_url()
        if url:
            # Conexão remota (HTTPS)
            with duckdb.connect(":memory:") as con:
                con.execute("INSTALL httpfs; LOAD httpfs;")
                con.execute(f"ATTACH '{url}' AS analysis_db (READ_ONLY);")
                con.execute("USE analysis_db;")
                return con.execute(sql, params).fetchdf()
        else:
            # Conexão local
            with duckdb.connect(str(v2_duckdb_path()), read_only=True) as con:
                return con.execute(sql, params).fetchdf()
    except Exception as e:
        print(f"Erro ao consultar duckdb: {e}")
        return _empty_df()


@lru_cache(maxsize=1)
def _tables() -> frozenset[str]:
    df = _query_df("SHOW TABLES")
    if df.empty:
        return frozenset()
    return frozenset(str(v) for v in df.iloc[:, 0].tolist())


def _has_table(name: str) -> bool:
    return name in _tables()


def severity_from_rank(rank: Any) -> dict[str, Any]:
    try:
        value = int(rank)
    except (TypeError, ValueError):
        value = 0
    label, color = SEVERITY_BY_RANK.get(value, SEVERITY_BY_RANK[0])
    return {"severity_rank": value, "severity_label": label, "severity_hex": color}


def _apply_severity_labels(
    df: pd.DataFrame,
    *,
    rank_col: str = "severity_rank",
    label_col: str = "severity_label",
    hex_col: str = "severity_hex",
) -> pd.DataFrame:
    if df.empty or rank_col not in df:
        return df
    labeled = df.copy()
    labels = [severity_from_rank(value) for value in labeled[rank_col].tolist()]
    labeled[label_col] = [item["severity_label"] for item in labels]
    labeled[hex_col] = [item["severity_hex"] for item in labels]
    return labeled


@lru_cache(maxsize=1)
def municipalities() -> pd.DataFrame:
    if has_v2() and _has_table("municipalities"):
        df = _query_df(
            """
            SELECT
                municipio_codigo AS municipality_code,
                municipio_nome AS municipality_name,
                uf,
                population,
                lat,
                lon,
                has_dlnm,
                is_default,
                mean_daily_deaths AS mean_deaths_day,
                mmt,
                p99,
                p995
            FROM municipalities
            ORDER BY uf, municipality_name
            """
        )
        if not df.empty:
            df["municipality_code"] = df["municipality_code"].astype(str).str.zfill(7)
            return df

    meta = artifacts.load_meta() or {}
    default = meta.get("analysis_municipio") or {}
    rows: list[dict[str, Any]] = []
    for item in meta.get("municipios") or []:
        code = str(item.get("codigo") or item.get("municipality_code") or "").zfill(7)
        if not code.strip("0"):
            continue
        rows.append(
            {
                "municipality_code": code,
                "municipality_name": item.get("nome") or item.get("municipality_name") or code,
                "uf": item.get("uf") or default.get("uf") or "-",
                "population": item.get("populacao") or item.get("population"),
                "lat": item.get("lat"),
                "lon": item.get("lon"),
                "has_dlnm": code == str(default.get("codigo") or "").zfill(7),
                "is_default": code == str(default.get("codigo") or "").zfill(7),
                "mean_deaths_day": item.get("obitos_dia_media"),
                "mmt": meta.get("mmt"),
                "p99": meta.get("p99"),
                "p995": meta.get("p995"),
            }
        )
    if not rows and default:
        code = str(default.get("codigo") or "").zfill(7)
        rows.append(
            {
                "municipality_code": code,
                "municipality_name": default.get("nome") or code,
                "uf": default.get("uf") or "-",
                "population": default.get("populacao"),
                "lat": None,
                "lon": None,
                "has_dlnm": True,
                "is_default": True,
                "mean_deaths_day": default.get("obitos_dia_media"),
                "mmt": meta.get("mmt"),
                "p99": meta.get("p99"),
                "p995": meta.get("p995"),
            }
        )
    return pd.DataFrame(rows)


def available_ufs() -> list[str]:
    df = municipalities()
    if df.empty or "uf" not in df:
        return []
    return sorted(str(v) for v in df["uf"].dropna().unique().tolist())


def municipalities_for_uf(uf: str | None = None) -> pd.DataFrame:
    df = municipalities()
    if df.empty or uf in (None, "Todas"):
        return df
    return df[df["uf"] == uf].reset_index(drop=True)


def default_municipality_code(uf: str | None = None) -> str | None:
    df = municipalities_for_uf(uf)
    if df.empty:
        return None
    if "is_default" in df:
        default_rows = df[df["is_default"].astype(bool)]
        if not default_rows.empty:
            return str(default_rows.iloc[0]["municipality_code"]).zfill(7)
    if "population" in df:
        ranked = df.sort_values("population", ascending=False, na_position="last")
        return str(ranked.iloc[0]["municipality_code"]).zfill(7)
    return str(df.iloc[0]["municipality_code"]).zfill(7)


def resolve_municipality_code(requested: str | None, uf: str | None = None) -> str | None:
    df = municipalities_for_uf(uf)
    requested_code = None if requested in (None, "", "Todos") else str(requested).zfill(7)
    if requested_code and has_v2() and not df.empty:
        available = {str(v).zfill(7) for v in df["municipality_code"].tolist()}
        if requested_code in available:
            return requested_code
    return default_municipality_code(uf)


def scope_from_filters(uf: str | None, municipality_code: str | None) -> tuple[str, str]:
    if has_v2():
        if municipality_code not in (None, "", "Todos"):
            return "municipality", str(municipality_code).zfill(7)
        default_code = default_municipality_code(uf if uf not in (None, "", "Todas") else None)
        if default_code:
            return "municipality", default_code
    return "all", "all"


@lru_cache(maxsize=64)
def explore_summary(scope_type: str = "all", scope_id: str = "all") -> dict[str, Any] | None:
    if has_v2() and _has_table("explore_overview"):
        overview = _query_df(
            "SELECT * FROM explore_overview WHERE scope_type = ? AND scope_id = ? LIMIT 1",
            (scope_type, scope_id),
        )
        if overview.empty and scope_type != "all":
            overview = _query_df(
                "SELECT * FROM explore_overview WHERE scope_type = 'all' AND scope_id = 'all' LIMIT 1"
            )
        if not overview.empty:
            row = overview.iloc[0].to_dict()
            climate = _query_df(
                """
                SELECT variable, variable_label, mean, std, min, p05, p50, p95, max
                FROM climate_summary
                WHERE scope_type = ? AND scope_id = ?
                ORDER BY variable
                """,
                (scope_type, scope_id),
            )
            season = _query_df(
                """
                SELECT
                    month,
                    temperature_mean,
                    heat_index_mean,
                    deaths_mean,
                    admissions_mean,
                    excess_mort_pct_mean
                FROM seasonality
                WHERE scope_type = ? AND scope_id = ?
                ORDER BY month
                """,
                (scope_type, scope_id),
            )
            forecast_code = (
                scope_id
                if scope_type == "municipality"
                else default_municipality_code(scope_id if scope_type == "uf" else None)
            )
            max_severity = severity_from_rank(row.get("max_severity_rank"))
            return {
                "scope_type": row.get("scope_type"),
                "scope_id": row.get("scope_id"),
                "scope_label": row.get("scope_label"),
                "n_municipios": row.get("n_municipalities"),
                "n_dias": row.get("n_days"),
                "date_range": {"start": row.get("date_start"), "end": row.get("date_end")},
                "sources_label": "IBGE, DataSUS",
                "mmt": None,
                "max_severity": max_severity,
                "sus": {
                    "total_obitos": row.get("total_deaths"),
                    "obitos_dia_media": row.get("mean_daily_deaths"),
                    "total_internacoes": row.get("total_admissions"),
                    "internacoes_dia_media": row.get("mean_daily_admissions"),
                },
                "clima": {
                    str(item["variable"]): {
                        "label": item.get("variable_label"),
                        "mean": item["mean"],
                        "std": item["std"],
                        "min": item["min"],
                        "p05": item["p05"],
                        "p50": item["p50"],
                        "p95": item["p95"],
                        "max": item["max"],
                    }
                    for item in climate.to_dict("records")
                },
                "sazonalidade": {
                    "temp_mensal": season["temperature_mean"].tolist() if not season.empty else [],
                    "hi_mensal": season["heat_index_mean"].tolist() if not season.empty else [],
                    "obitos_mensal": season["deaths_mean"].tolist() if not season.empty else [],
                    "internacoes_mensal": season["admissions_mean"].tolist() if not season.empty else [],
                    "excesso_mensal": season["excess_mort_pct_mean"].tolist() if not season.empty else [],
                },
                "forecast_temperature": forecast_temperature(forecast_code).to_dict("records")
                if forecast_code
                else [],
                "forecast_heat_excess": forecast_heat_excess(forecast_code).to_dict("records")
                if forecast_code
                else [],
            }
    return artifacts.load_explore_summary()


@lru_cache(maxsize=64)
def analysis_meta(municipality_code: str | None = None) -> dict[str, Any] | None:
    code = resolve_municipality_code(municipality_code)
    if has_v2() and code:
        df = municipalities()
        row_df = df[df["municipality_code"] == code] if not df.empty else pd.DataFrame()
        attributable = attributable_metrics(code)
        man = manifest() or {}
        if not row_df.empty:
            row = row_df.iloc[0].to_dict()
            return {
                "mmt": row.get("mmt"),
                "p99": row.get("p99"),
                "p995": row.get("p995"),
                "reference": row.get("mmt"),
                "date_range": man.get("date_range") or {},
                "sources": man.get("sources") or ["IBGE", "DataSUS"],
                "analysis_municipio": {
                    "codigo": row.get("municipality_code"),
                    "nome": row.get("municipality_name"),
                    "uf": row.get("uf"),
                    "populacao": row.get("population"),
                    "obitos_dia_media": row.get("mean_deaths_day"),
                },
                "attributable": attributable or {},
            }
    return artifacts.load_meta()


@lru_cache(maxsize=64)
def attributable_metrics(municipality_code: str) -> dict[str, Any] | None:
    if has_v2() and _has_table("attributable"):
        df = _query_df(
            """
            SELECT
                attributable_deaths AS an,
                attributable_deaths_lo AS an_lo,
                attributable_deaths_hi AS an_hi,
                attributable_fraction AS af,
                attributable_fraction_lo AS af_lo,
                attributable_fraction_hi AS af_hi,
                heat_attributable_deaths AS an_heat,
                cold_attributable_deaths AS an_cold
            FROM attributable
            WHERE municipio_codigo = ?
            LIMIT 1
            """,
            (str(municipality_code).zfill(7),),
        )
        if not df.empty:
            return df.iloc[0].to_dict()
    meta = artifacts.load_meta() or {}
    return meta.get("attributable")


def _dlnm_table(table: str, municipality_code: str | None) -> pd.DataFrame | None:
    code = resolve_municipality_code(municipality_code)
    if has_v2() and code and _has_table(table):
        df = _query_df(f"SELECT * FROM {table} WHERE municipio_codigo = ?", (code,))
        if not df.empty:
            return df.drop(columns=["municipio_codigo", "municipality_code"], errors="ignore")
    return None


@lru_cache(maxsize=64)
def dlnm_raw_bins(municipality_code: str | None = None) -> pd.DataFrame | None:
    df = _dlnm_table("dlnm_raw_bins", municipality_code)
    return df if df is not None else artifacts.load_raw_bins()


@lru_cache(maxsize=64)
def dlnm_rr_surface(municipality_code: str | None = None) -> pd.DataFrame | None:
    df = _dlnm_table("dlnm_rr_surface", municipality_code)
    return df if df is not None else artifacts.load_rr_surface()


@lru_cache(maxsize=64)
def dlnm_rr_cumulative(municipality_code: str | None = None) -> pd.DataFrame | None:
    df = _dlnm_table("dlnm_rr_cumulative", municipality_code)
    return df if df is not None else artifacts.load_rr_cumulative()


@lru_cache(maxsize=64)
def dlnm_lag_at_extreme(municipality_code: str | None = None) -> pd.DataFrame | None:
    df = _dlnm_table("dlnm_lag_at_extreme", municipality_code)
    return df if df is not None else artifacts.load_lag_at_extreme()


@lru_cache(maxsize=64)
def dlnm_validation(municipality_code: str | None = None) -> pd.DataFrame | None:
    df = _dlnm_table("dlnm_validation", municipality_code)
    return df if df is not None else artifacts.load_validation()


@lru_cache(maxsize=32)
def home_color_payload(horizon: int) -> dict[str, str] | None:
    if has_v2() and _has_table("home_snapshot"):
        df = _query_df(
            """
            SELECT municipio_codigo, severity_hex
            FROM home_snapshot
            WHERE horizon = ?
            """,
            (int(horizon),),
        )
        if not df.empty:
            return {
                str(row["municipio_codigo"]).zfill(7): str(row["severity_hex"])
                for row in df.to_dict("records")
            }
    return None


@lru_cache(maxsize=32)
def home_summary(horizon: int) -> dict[str, Any] | None:
    if has_v2() and _has_table("home_snapshot"):
        df = _query_df(
            """
            SELECT
                count(DISTINCT municipio_codigo) AS municipalities,
                sum(CASE WHEN severity_rank > 0 THEN 1 ELSE 0 END) AS alerts,
                max(severity_rank) AS max_severity_rank
            FROM home_snapshot
            WHERE horizon = ?
            """,
            (int(horizon),),
        )
        if not df.empty:
            row = df.iloc[0].to_dict()
            severity = severity_from_rank(row.get("max_severity_rank"))
            return {
                "municipalities": row.get("municipalities"),
                "alerts": row.get("alerts"),
                **severity,
            }
    return None


@lru_cache(maxsize=64)
def home_top_municipalities(horizon: int, uf: str | None = None, limit: int = 8) -> pd.DataFrame:
    if has_v2():
        params: list[Any] = [int(horizon)]
        where = ["horizon = ?"]
        if uf not in (None, "", "Todas"):
            where.append("uf = ?")
            params.append(str(uf))
        params.append(int(limit))

        table = "home_top_municipalities" if _has_table("home_top_municipalities") else "home_snapshot"
        rank_expr = "rank" if table == "home_top_municipalities" else "row_number() OVER () AS rank"
        df = _query_df(
            f"""
            SELECT
                {rank_expr},
                municipio_codigo AS municipality_code,
                municipality_name,
                uf,
                severity_rank,
                severity_label,
                severity_hex,
                heat_index AS heat_index_c,
                excess_mort_pct,
                consecutive_days AS days_to_event
            FROM {table}
            WHERE {' AND '.join(where)}
            ORDER BY severity_rank DESC, excess_mort_pct DESC, heat_index DESC
            LIMIT ?
            """,
            tuple(params),
        )
        if not df.empty:
            return _apply_severity_labels(df)
    return _empty_df()


@lru_cache(maxsize=64)
def home_table(horizon: int, uf: str | None = None, limit: int = 400) -> pd.DataFrame:
    if has_v2() and _has_table("home_snapshot"):
        params: list[Any] = [int(horizon)]
        where = ["horizon = ?"]
        if uf not in (None, "", "Todas"):
            where.append("uf = ?")
            params.append(str(uf))
        params.append(int(limit))
        df = _query_df(
            f"""
            SELECT
                municipio_codigo AS Codigo,
                municipality_name AS Municipio,
                uf AS UF,
                severity_rank,
                severity_label AS Severidade,
                heat_index AS "HI (C)",
                excess_mort_pct AS "Excesso (%)",
                consecutive_days AS "Dias ate evento"
            FROM home_snapshot
            WHERE {' AND '.join(where)}
            ORDER BY severity_rank DESC, excess_mort_pct DESC, heat_index DESC
            LIMIT ?
            """,
            tuple(params),
        )
        return _apply_severity_labels(df, label_col="Severidade")
    return _empty_df()


@lru_cache(maxsize=128)
def home_table_alerts(
    uf: str | None = None,
    municipality_code: str | None = None,
    limit: int = 400,
) -> pd.DataFrame:
    if has_v2() and _has_table("home_snapshot"):
        params: list[Any] = []
        where = ["horizon BETWEEN 1 AND 7"]
        if uf not in (None, "", "Todas"):
            where.append("uf = ?")
            params.append(str(uf))
        if municipality_code not in (None, "", "Todos"):
            where.append("municipio_codigo = ?")
            params.append(str(municipality_code).zfill(7))
        params.append(int(limit))
        df = _query_df(
            f"""
            WITH filtered AS (
                SELECT *
                FROM home_snapshot
                WHERE {' AND '.join(where)}
            ),
            alert_days AS (
                SELECT
                    municipio_codigo,
                    string_agg(strftime(forecast_date, '%d/%m/%Y'), '; ' ORDER BY forecast_date)
                        FILTER (WHERE severity_rank > 0) AS alert_dates
                FROM filtered
                GROUP BY municipio_codigo
            ),
            ranked AS (
                SELECT
                    *,
                    row_number() OVER (
                        PARTITION BY municipio_codigo
                        ORDER BY severity_rank DESC, excess_mort_pct DESC, heat_index DESC, horizon ASC
                    ) AS rn
                FROM filtered
            )
            SELECT
                r.municipio_codigo AS Codigo,
                r.municipality_name AS Municipio,
                r.uf AS UF,
                r.severity_rank,
                r.severity_label AS Alerta,
                r.severity_hex AS severity_hex,
                r.heat_index AS "HI (°C)",
                r.excess_mort_pct AS "Excesso (%)",
                coalesce(a.alert_dates, '-') AS Dias
            FROM ranked r
            LEFT JOIN alert_days a USING (municipio_codigo)
            WHERE r.rn = 1
            ORDER BY r.severity_rank DESC, r.excess_mort_pct DESC, r.heat_index DESC
            LIMIT ?
            """,
            tuple(params),
        )
        return _apply_severity_labels(df, label_col="Alerta")
    return _empty_df()


@lru_cache(maxsize=128)
def forecast_temperature(municipality_code: str | None) -> pd.DataFrame:
    code = resolve_municipality_code(municipality_code)
    if has_v2() and code and _has_table("forecast_temperature_7d"):
        return _query_df(
            """
            SELECT lead_day, horizon, date, temp_mean, temp_lo, temp_hi
            FROM forecast_temperature_7d
            WHERE municipio_codigo = ?
            ORDER BY lead_day
            """,
            (code,),
        )
    return _empty_df()


@lru_cache(maxsize=128)
def forecast_heat_excess(municipality_code: str | None) -> pd.DataFrame:
    code = resolve_municipality_code(municipality_code)
    if has_v2() and code and _has_table("forecast_heat_excess_7d"):
        return _query_df(
            """
            SELECT
                lead_day,
                horizon,
                date,
                heat_index_mean,
                heat_index_lo,
                heat_index_hi,
                excess_mort_pct_mean,
                excess_mort_pct_lo,
                excess_mort_pct_hi,
                severity_label,
                severity_rank,
                severity_hex
            FROM forecast_heat_excess_7d
            WHERE municipio_codigo = ?
            ORDER BY lead_day
            """,
            (code,),
        )
    return _empty_df()


@lru_cache(maxsize=64)
def hhws_metrics(scope_type: str, scope_id: str) -> dict[str, Any] | None:
    if has_v2() and _has_table("hhws_metrics"):
        df = _query_df(
            "SELECT * FROM hhws_metrics WHERE scope_type = ? AND scope_id = ? LIMIT 1",
            (scope_type, scope_id),
        )
        if not df.empty:
            return df.iloc[0].to_dict()
    return None


def clear_store_cache() -> None:
    has_v2.cache_clear()
    manifest.cache_clear()
    _tables.cache_clear()
    municipalities.cache_clear()
    explore_summary.cache_clear()
    analysis_meta.cache_clear()
    attributable_metrics.cache_clear()
    dlnm_raw_bins.cache_clear()
    dlnm_rr_surface.cache_clear()
    dlnm_rr_cumulative.cache_clear()
    dlnm_lag_at_extreme.cache_clear()
    dlnm_validation.cache_clear()
    home_color_payload.cache_clear()
    home_summary.cache_clear()
    home_top_municipalities.cache_clear()
    home_table.cache_clear()
    home_table_alerts.cache_clear()
    forecast_temperature.cache_clear()
    forecast_heat_excess.cache_clear()
    hhws_metrics.cache_clear()
    artifacts.clear_artifact_cache()
