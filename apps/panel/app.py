"""Shiny for Python panel for synthetic SACS alerts.

Top menu: Home, Municipios, Explorar dados, Analise and Sobre.
A floating footer with supporter logos and links is shown on every page.

Performance notes:
- Geometry is loaded once per scope (cached in ``geo.load_municipality_polygons``); the
  scope is configurable via ``Settings.map_scope`` (default ``brasil`` = all ~5573 shapes).
- No periodic full rebuild; auto-refresh is opt-in via ``SACS_MAP_AUTOREFRESH_SECONDS``.
"""

from __future__ import annotations

import datetime as dt
import functools
import json
import math
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
from shiny import App, reactive, render, ui
from shinywidgets import output_widget, render_widget

from sacs_core import geo, hhws
from sacs_core.analysis import charts as analysis_charts
from sacs_core.analysis import store as analysis_store
from sacs_core.config import AMAZONIA_LEGAL_UFS, MAP_SCOPES, get_settings
from sacs_core.db import list_alerts, list_alerts_for_municipality
from sacs_core.schemas import AlertRecord
from sacs_core.severity import SEVERITY_LABELS, SEVERITY_ORDER
from sacs_core.synthetic import seed_database

PANEL_DIR = Path(__file__).parent
PROJECT_ROOT = PANEL_DIR.parent.parent
TILES_DIR = (PROJECT_ROOT / "data" / "tiles").resolve()
ASSETS_DIR = (PANEL_DIR / "www" / "assets").resolve()
SETTINGS = get_settings()
MAP_SCOPE = SETTINGS.map_scope if SETTINGS.map_scope in MAP_SCOPES else "brasil"
MAP_ENGINE = SETTINGS.map_engine if SETTINGS.map_engine in {"plotly", "maplibre"} else "plotly"

TARGETS = {
    "sensibilidade": 0.80,
    "especificidade": 0.70,
    "ppv": 0.65,
    "pss": 0.30,
}
ALERT_COLUMNS = [
    "municipality_code",
    "municipality_name",
    "uf",
    "valid_from",
    "severity",
    "status",
    "temperature_c",
    "heat_index_c",
    "excess_mort_pct",
    "expected_hospitalizations",
    "expected_deaths",
]
_TABLE_LIMIT = 400
DEFAULT_MUNICIPALITY_CODE = "1100205"
DEFAULT_UF = "RO"
FORECAST_CHOICES = {str(d): f"{d} dia{'s' if d > 1 else ''}" for d in range(1, 8)}
SUPPORTER_LOGOS = [
    ("Fiocruz Rondônia", "assets/logo_ccsro_fiocruz.png"),
    ("INCT Conexão", "assets/logo_inct_conexao.png"),
]
PROJECT_DEVELOPERS = [
    {
        "name": "Dr. Max Anjos",
        "role": "Coordenador e Mantenedor Principal",
        "institution": "Fundação Oswaldo Cruz Rondônia (FIOCRUZ-RO / CCSRO)",
        "github": "https://github.com/ByMaxAnjos",
        "linkedin": "https://linkedin.com/in/maxanjos",
    },
    {
        "name": "Marlon Resende Faria",
        "role": "Desenvolvedor Sênior R/Python",
        "institution": "Universidade de São Paulo (USP)",
        "github": "https://github.com/MarlonRF",
        "linkedin": "https://www.linkedin.com/in/marlon-f-881159113",
    },
    {
        "name": "Andrey Araújo",
        "role": "Contribuidor do Projeto",
        "institution": "INCT-CONEXÃO",
        "github": None,
        "linkedin": None,
    },
     {
        "name": "Thauã Menezes",
        "role": "Contribuidor do Projeto",
        "institution": "INCT-CONEXÃO",
        "linkedin": None,
        "github": "https://github.com/thauamenezez",
    },
    {
        "name": "Nathalia Albuquerque",
        "role": "Contribuidor do Projeto",
        "institution": "INCT-CONEXÃO",
        "linkedin": None,
        "github": None,
    },
]
SEVERITY_KEYS = ["green", "yellow", "orange", "red", "extreme"]

SEVERITY_CRITERIA: dict[str, str] = {
    "green": "Normal: Condições climáticas dentro do esperado. Sem risco adicional identificado para a população.",
    "yellow": "Atenção: Calor moderado. Grupos vulneráveis (idosos, crianças, trabalhadores externos) devem redobrar cuidados.",
    "orange": "Aviso: Calor elevado com potencial impacto à saúde. Recomenda-se atenção preventiva das equipes de saúde.",
    "red": "Emergência: Calor intenso com risco alto de mortalidade. Acionar protocolos de resposta em saúde.",
    "extreme": "Extrema: Evento de calor extremo. Mobilização máxima dos sistemas de saúde e proteção civil.",
}


def _bootstrap_db_once() -> None:
    """Seed the DB at process startup if empty. Idempotent."""
    if not list_alerts(limit=1):
        seed_database()


_bootstrap_db_once()


# --------------------------------------------------------------------------- #
# Municipality choices cache — populated at startup for instant UF switching
# --------------------------------------------------------------------------- #
_MUNI_CHOICES_V2: dict[str | None, dict[str, str]] = {}


def _get_muni_choices_v2(uf: str | None) -> dict[str, str]:
    key = uf if uf not in (None, "Todas") else None
    if key not in _MUNI_CHOICES_V2:
        summary = analysis_store.municipalities_for_uf(uf)
        if not summary.empty and "municipality_code" in summary.columns:
            _MUNI_CHOICES_V2[key] = {
                str(row.municipality_code): f"{row.municipality_name}/{row.uf}"
                for row in summary.itertuples()
            }
        else:
            _MUNI_CHOICES_V2[key] = {}
    return _MUNI_CHOICES_V2[key]


def _prewarm_muni_cache() -> None:
    if analysis_store.data_mode() != "v2":
        return
    for uf in analysis_store.available_ufs():
        _get_muni_choices_v2(uf)


_prewarm_muni_cache()


# --------------------------------------------------------------------------- #
# Data helpers
# --------------------------------------------------------------------------- #
def _alert_records(limit: int = 10_000) -> list[AlertRecord]:
    return list_alerts(limit=limit)


def _alerts_frame(alerts: list[AlertRecord]) -> pd.DataFrame:
    if not alerts:
        return pd.DataFrame(columns=ALERT_COLUMNS)
    df = pd.DataFrame([alert.model_dump(mode="json") for alert in alerts])
    df["valid_from"] = pd.to_datetime(df["valid_from"])
    df["date"] = df["valid_from"].dt.date
    df["severity_rank"] = df["severity"].map(SEVERITY_ORDER)
    return df


def _highest_severity(values: pd.Series) -> str:
    valid = [str(v) for v in values if str(v) in SEVERITY_ORDER]
    if not valid:
        return "-"
    return max(valid, key=lambda v: SEVERITY_ORDER[v])


def _snapshot_date(df: pd.DataFrame, horizon: int) -> dt.date | None:
    """Map a 1-7 day forecast horizon onto an available snapshot date.

    The first date in the data is treated as the anchor ("today"); the horizon selects the
    latest available day at or before anchor + horizon.
    """
    if df.empty:
        return None
    dates = sorted(df["date"].unique())
    target = dates[0] + dt.timedelta(days=int(horizon))
    candidates = [d for d in dates if d <= target]
    return candidates[-1] if candidates else dates[0]


def _snapshot_records(records: list[AlertRecord], snap_date: dt.date | None) -> list[AlertRecord]:
    if snap_date is None:
        return list(records)
    return [r for r in records if r.valid_from.date() == snap_date]


def _municipality_summary(df: pd.DataFrame) -> pd.DataFrame:
    """One row per municipality (its latest alert), for the selectable table."""
    cols = ["Codigo", "Municipio", "UF", "Severidade", "HI (C)", "Excesso (%)"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    latest = df.loc[df.groupby("municipality_code")["valid_from"].idxmax()]
    out = pd.DataFrame(
        {
            "Codigo": latest["municipality_code"].to_numpy(),
            "Municipio": latest["municipality_name"].to_numpy(),
            "UF": latest["uf"].to_numpy(),
            "Severidade": latest["severity"].map(lambda s: SEVERITY_LABELS.get(s, s)).to_numpy(),
            "HI (°C)": latest["heat_index_c"].round(1).to_numpy(),
            "Excesso (%)": latest["excess_mort_pct"].round(1).to_numpy(),
        }
    )
    return out.sort_values(["UF", "Municipio"]).reset_index(drop=True)


# --------------------------------------------------------------------------- #
# Map helpers
# --------------------------------------------------------------------------- #
def _scope_filters(df: pd.DataFrame) -> tuple[list[str] | None, list[str] | None]:
    if MAP_SCOPE == "amazonia":
        return sorted(AMAZONIA_LEGAL_UFS), None
    if MAP_SCOPE == "brasil":
        return None, None
    codes = sorted(df["municipality_code"].dropna().unique().tolist()) if not df.empty else []
    return None, codes


def _scoped_geometries(df: pd.DataFrame) -> dict[str, Any]:
    ufs, codes = _scope_filters(df)
    return geo.load_municipality_polygons(
        ufs=ufs, codes=codes, simplify=SETTINGS.map_simplify_tolerance
    )


def _prewarm_geometry() -> None:
    """Build the scoped FeatureCollection once at startup so the first request is fast."""
    try:
        _scoped_geometries(_alerts_frame(_alert_records()))
    except Exception:  # pragma: no cover - best-effort warmup, never block startup
        pass


def _alert_color_payload(records: list[AlertRecord]) -> dict[str, str]:
    """Map each alerted municipality (snapshot) to its severity hex, for the maplibre engine.

    The maplibre engine never builds the server-side FeatureCollection: geometry comes from
    PMTiles in the browser; only this small {cod_ibge: hex} payload crosses the websocket.
    """
    payload: dict[str, str] = {}
    for record in records:
        code = str(record.municipality_code)
        payload[code] = geo.SEVERITY_HEX.get(record.severity.value, geo.NO_ALERT_HEX)
    return payload


# The Plotly engine pre-builds geometry; the maplibre engine loads tiles in the browser.
if MAP_ENGINE == "plotly":
    _prewarm_geometry()


def _collect_coords(coords: Any, lons: list[float], lats: list[float]) -> None:
    if not coords:
        return
    if isinstance(coords[0], (int, float)):
        lons.append(float(coords[0]))
        lats.append(float(coords[1]))
        return
    for item in coords:
        _collect_coords(item, lons, lats)


def _center_zoom(features: dict[str, Any]) -> tuple[dict[str, float], float]:
    if MAP_SCOPE == "brasil":
        return {"lon": -54.0, "lat": -15.0}, 3.0
    lons: list[float] = []
    lats: list[float] = []
    for feature in features.get("features", []):
        _collect_coords(feature.get("geometry", {}).get("coordinates"), lons, lats)
    if not lons:
        return {"lon": -55.0, "lat": -12.0}, 3.2
    min_lon, max_lon = min(lons), max(lons)
    min_lat, max_lat = min(lats), max(lats)
    center = {"lon": (min_lon + max_lon) / 2, "lat": (min_lat + max_lat) / 2}
    span = max(max_lon - min_lon, max_lat - min_lat, 0.5)
    zoom = max(2.0, min(math.log2(360.0 / span) - 0.6, 9.0))
    return center, zoom


def _severity_colorscale() -> list[list[Any]]:
    colors = [geo.NO_ALERT_HEX, *[geo.SEVERITY_HEX[k] for k in SEVERITY_KEYS]]
    n = len(colors)  # 6 — each color spans 1/6 of [0, n]
    scale: list[list[Any]] = []
    for rank, color in enumerate(colors):
        scale.append([rank / n, color])
        scale.append([(rank + 1) / n, color])
    return scale


def _empty_figure(title: str) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(title=title, template="plotly_white", height=460)
    return fig


def _build_map(alerts: list[AlertRecord], features: dict[str, Any]) -> go.Figure:
    if not features.get("features"):
        fig = _empty_figure("Sem municipios para exibir")
        fig.update_layout(height=None, autosize=True)
        return fig
    locations, z_values = geo.severity_ranks(alerts, features)
    customdata = [
        [
            f.get("properties", {}).get("municipality_name", "-"),
            f.get("properties", {}).get("uf", "-"),
            f.get("properties", {}).get("municipality_code", "-"),
        ]
        for f in features.get("features", [])
    ]
    center, zoom = _center_zoom(features)
    fig = go.Figure(
        go.Choroplethmap(
            geojson=features,
            locations=locations,
            z=z_values,
            featureidkey="properties.municipality_code",
            colorscale=_severity_colorscale(),
            zmin=0,
            zmax=6,
            marker_line_color="#FFFFFF",
            marker_line_width=0.3,
            customdata=customdata,
            hovertemplate=(
                "<b>%{customdata[0]}</b><br>"
                "UF: %{customdata[1]}<br>"
                "Codigo: %{customdata[2]}<br>"
                "Severidade: %{z}<extra></extra>"
            ),
            showscale=False,
        )
    )
    fig.update_layout(
        map_style="carto-positron",
        map_center=center,
        map_zoom=zoom,
        margin={"r": 0, "t": 0, "l": 0, "b": 0},
        autosize=True,
    )
    return fig


def _municipality_series(records: pd.DataFrame | list[AlertRecord], code: str | None) -> go.Figure:
    if not code:
        return _empty_figure("Selecione um município na tabela")
    df = records if isinstance(records, pd.DataFrame) else _alerts_frame(records)
    if df.empty:
        return _empty_figure("Sem dados para o município")
    sub = df[df["municipality_code"] == code].sort_values("valid_from")
    if sub.empty:
        return _empty_figure("Sem dados para o município")
    name = f"{sub['municipality_name'].iloc[0]}/{sub['uf'].iloc[0]}"
    fig = go.Figure()
    fig.add_trace(
        go.Scattergl(
            x=sub["date"],
            y=sub["heat_index_c"],
            mode="lines+markers",
            name="Índice de calor",
            line={"color": geo.SEVERITY_HEX["orange"]},
            marker={"size": 6},
        )
    )
    fig.add_trace(
        go.Scattergl(
            x=sub["date"],
            y=sub["excess_mort_pct"],
            mode="lines+markers",
            name="Excesso (%)",
            line={"color": geo.SEVERITY_HEX["red"]},
            marker={"size": 6},
        )
    )
    fig.update_layout(
        title=f"Série temporal — {name}",
        template="plotly_white",
        height=520,
        margin={"r": 20, "t": 56, "l": 20, "b": 60},
        legend={"orientation": "h", "yanchor": "top", "y": -0.18, "x": 0},
        xaxis_title="Data",
        yaxis_title="Valor",
    )
    return fig


def _municipality_series_view(records: list[AlertRecord], code: str | None) -> ui.Tag:
    if not code:
        return ui.tags.div(
            ui.tags.p("Selecione um município na tabela.", class_="empty-state"),
            class_="series-placeholder",
        )
    df = _alerts_frame(records)
    if df.empty:
        return ui.tags.div(
            ui.tags.p("Sem dados para o município.", class_="empty-state"),
            class_="series-placeholder",
        )
    sub = df[df["municipality_code"] == code].sort_values("valid_from")
    if sub.empty:
        return ui.tags.div(
            ui.tags.p("Sem dados para o município.", class_="empty-state"),
            class_="series-placeholder",
        )

    width, height = 760, 420
    left, right, top, bottom = 58, 22, 28, 48
    heat = [float(v) for v in sub["heat_index_c"].tolist()]
    excess = [float(v) for v in sub["excess_mort_pct"].tolist()]
    values = heat + excess
    ymin, ymax = min(values), max(values)
    if math.isclose(ymin, ymax):
        ymin -= 1.0
        ymax += 1.0

    def points(series: list[float]) -> str:
        out = []
        count = max(len(series) - 1, 1)
        for idx, value in enumerate(series):
            x = left + idx * (width - left - right) / count
            y = top + (ymax - value) * (height - top - bottom) / (ymax - ymin)
            out.append(f"{x:.1f},{y:.1f}")
        return " ".join(out)

    dates = sub["date"].astype(str).tolist()
    title = f"{sub['municipality_name'].iloc[0]}/{sub['uf'].iloc[0]}"
    return ui.tags.div(
        ui.tags.div(title, class_="series-title"),
        ui.Tag(
            "svg",
            ui.Tag("line", x1=left, y1=top, x2=left, y2=height - bottom, class_="series-axis"),
            ui.Tag(
                "line",
                x1=left,
                y1=height - bottom,
                x2=width - right,
                y2=height - bottom,
                class_="series-axis",
            ),
            ui.Tag("text", f"{ymax:.1f}", x=8, y=top + 5, class_="series-tick"),
            ui.Tag("text", f"{ymin:.1f}", x=8, y=height - bottom + 4, class_="series-tick"),
            ui.Tag("text", dates[0], x=left, y=height - 14, class_="series-tick"),
            ui.Tag(
                "text",
                dates[-1],
                x=width - right,
                y=height - 14,
                class_="series-tick series-tick-end",
                **{"text-anchor": "end"},
            ),
            ui.Tag(
                "polyline",
                points=points(heat),
                fill="none",
                stroke=geo.SEVERITY_HEX["orange"],
                **{"stroke-width": "3", "stroke-linecap": "round", "stroke-linejoin": "round"},
            ),
            ui.Tag(
                "polyline",
                points=points(excess),
                fill="none",
                stroke=geo.SEVERITY_HEX["red"],
                **{"stroke-width": "3", "stroke-linecap": "round", "stroke-linejoin": "round"},
            ),
            viewBox=f"0 0 {width} {height}",
            class_="series-svg",
            preserveAspectRatio="xMidYMid meet",
        ),
        ui.tags.div(
            ui.tags.span(
                ui.tags.span(class_="legend-swatch", style=f"background:{geo.SEVERITY_HEX['orange']};"),
                "Índice de calor",
                class_="series-legend-item",
            ),
            ui.tags.span(
                ui.tags.span(class_="legend-swatch", style=f"background:{geo.SEVERITY_HEX['red']};"),
                "Excesso (%)",
                class_="series-legend-item",
            ),
            class_="series-legend",
        ),
        class_="series-card",
    )


# --------------------------------------------------------------------------- #
# UI fragment helpers
# --------------------------------------------------------------------------- #
def _help_icon(tip: str) -> ui.Tag:
    return ui.tags.span(
        ui.tags.span("?", class_="help-icon"),
        ui.tags.span(tip, class_="help-tooltip"),
        class_="help-wrap",
    )


def _severity_badge(severity: str | None) -> ui.Tag:
    if not severity:
        return ui.tags.span("-")
    color = geo.SEVERITY_HEX.get(severity, "#6B7280")
    return ui.tags.span(
        SEVERITY_LABELS.get(severity, severity),
        class_="severity-badge",
        style=f"background:{color};",
    )


def _kpi_card(label: str, value: str, color: str) -> ui.Tag:
    return ui.tags.div(
        ui.tags.div(label, class_="kpi-label"),
        ui.tags.div(value, class_="kpi-value"),
        class_="kpi-card",
        style=f"border-top-color:{color};",
    )


def _alert_badge(label: Any, color: Any) -> ui.Tag:
    return ui.tags.span(
        str(label or "-"),
        class_="severity-badge alert-badge",
        style=f"background:{color or '#6B7280'};",
    )


def _format_table_date(value: Any) -> str:
    if value in (None, ""):
        return "-"
    if isinstance(value, pd.Timestamp):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, dt.datetime | dt.date):
        return value.strftime("%d/%m/%Y")
    try:
        return pd.Timestamp(value).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return str(value)


def _metric_card(label: str, value: float, target: float) -> ui.Tag:
    status = "ok" if value >= target else "below"
    return ui.tags.div(
        ui.tags.div(label, class_="metric-label"),
        ui.tags.div(f"{value:.2f}", class_="metric-value"),
        ui.tags.div(f"alvo {target:.2f}", class_="metric-target"),
        class_=f"metric-card {status}",
    )


def _severity_legend() -> ui.Tag:
    items = [
        ui.tags.div(
            ui.tags.span(class_="legend-swatch", style=f"background:{geo.SEVERITY_HEX[k]};"),
            ui.tags.span(SEVERITY_LABELS[k]),
            _help_icon(SEVERITY_CRITERIA[k]),
            class_="legend-item",
        )
        for k in SEVERITY_KEYS
    ]
    return ui.tags.div(*items, class_="severity-legend")


def _format_number(value: Any, decimals: int = 0) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "-"
    if not math.isfinite(number):
        return "-"
    text = f"{number:,.{decimals}f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _format_percent(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "-"
    if abs(number) <= 1:
        number *= 100
    return f"{number:.1f}%".replace(".", ",")


def _format_date_range(value: dict[str, Any] | None) -> str:
    if not value:
        return "-"

    def fmt(raw: Any) -> str:
        if not raw:
            return "-"
        try:
            return dt.date.fromisoformat(str(raw)).strftime("%d/%m/%Y")
        except ValueError:
            return str(raw)

    return f"{fmt(value.get('start'))} a {fmt(value.get('end'))}"


def _format_month_range(value: dict[str, Any] | None) -> str:
    if not value:
        return "-"

    months = (
        "jan",
        "fev",
        "mar",
        "abr",
        "mai",
        "jun",
        "jul",
        "ago",
        "set",
        "out",
        "nov",
        "dez",
    )

    def fmt(raw: Any) -> str:
        if not raw:
            return "-"
        try:
            date = dt.date.fromisoformat(str(raw))
        except ValueError:
            return str(raw)
        return f"{months[date.month - 1]}/{date.year}"

    start = fmt(value.get("start"))
    end = fmt(value.get("end"))
    return start if start == end else f"{start} a {end}"


def _kpi_card_detail(label: str, value: str, color: str, detail: str | None = None) -> ui.Tag:
    children: list[Any] = [
        ui.tags.div(label, class_="kpi-label"),
        ui.tags.div(value, class_="kpi-value"),
    ]
    if detail:
        children.append(ui.tags.div(detail, class_="kpi-detail"))
    return ui.tags.div(
        *children,
        class_="kpi-card",
        style=f"border-top-color:{color};",
    )


def _how_to(text: str | list[str] | tuple[str, ...]) -> ui.Tag:
    paragraphs = [text] if isinstance(text, str) else list(text)
    return ui.tags.details(
        ui.tags.summary("Como interpretar"),
        *[ui.tags.p(item) for item in paragraphs],
        class_="how-to",
    )


def _preferred_uf(ufs: list[str]) -> str:
    return DEFAULT_UF if DEFAULT_UF in ufs else "Todas"


def _preferred_municipality_code(uf: str | None = None) -> str | None:
    municipalities = analysis_store.municipalities_for_uf(uf)
    if not municipalities.empty and "municipality_code" in municipalities:
        available = {str(value).zfill(7) for value in municipalities["municipality_code"].tolist()}
        if DEFAULT_MUNICIPALITY_CODE in available:
            return DEFAULT_MUNICIPALITY_CODE
    return analysis_store.default_municipality_code(uf)


def _initial_filter_choices() -> tuple[list[str], dict[str, str], str, str]:
    ufs = ["Todas", *analysis_store.available_ufs()]
    selected_uf = _preferred_uf(ufs)
    municipalities = analysis_store.municipalities_for_uf(selected_uf)
    if municipalities.empty or "municipality_code" not in municipalities:
        return ufs, {"Todos": "Todos"}, selected_uf, "Todos"
    choices = {
        str(row.municipality_code): f"{row.municipality_name}/{row.uf}"
        for row in municipalities.itertuples()
    }
    selected = _preferred_municipality_code(selected_uf)
    if selected not in choices:
        selected = next(iter(choices), "Todos")
    return ufs, choices, selected_uf, selected


def _filter_bar(prefix: str) -> ui.Tag:
    uf_choices, muni_choices, selected_uf, selected_muni = _initial_filter_choices()
    return ui.layout_columns(
        ui.input_select(f"{prefix}_uf", "Estados", uf_choices, selected=selected_uf),
        ui.input_select(f"{prefix}_muni", "Municípios", muni_choices, selected=selected_muni),
        col_widths=[3, 4],
    )


def _home_top_table_view(df: pd.DataFrame) -> ui.Tag:
    if df.empty:
        return ui.tags.p("Nenhum município crítico para este horizonte.", class_="empty-state")
    rows = []
    for row in df.head(8).to_dict("records"):
        severity = str(row.get("severity_label") or row.get("Severidade") or "-")
        color = str(row.get("severity_hex") or geo.SEVERITY_HEX.get("green"))
        rows.append(
            ui.tags.tr(
                ui.tags.td(str(row.get("rank") or "")),
                ui.tags.td(f"{row.get('municipality_name') or row.get('Municipio')}/{row.get('uf') or row.get('UF')}"),
                ui.tags.td(ui.tags.span(severity, class_="severity-badge", style=f"background:{color};")),
                ui.tags.td(_format_number(row.get("heat_index_c") or row.get("HI (C)"), 1)),
                ui.tags.td(_format_number(row.get("excess_mort_pct") or row.get("Excesso (%)"), 1)),
            )
        )
    return ui.tags.table(
        ui.tags.thead(
            ui.tags.tr(
                ui.tags.th("#"),
                ui.tags.th("Município"),
                ui.tags.th("Severidade"),
                ui.tags.th("HI (°C)"),
                ui.tags.th("Excesso (%)"),
            )
        ),
        ui.tags.tbody(*rows),
        class_="sacs-table home-top-table",
    )


def _home_alerts_table_view(df: pd.DataFrame) -> ui.Tag:
    if df.empty:
        return ui.tags.p("Nenhum município encontrado para os filtros selecionados.", class_="empty-state")
    rows = []
    for row in df.to_dict("records"):
        rows.append(
            ui.tags.tr(
                ui.tags.td(str(row.get("Codigo") or "-")),
                ui.tags.td(str(row.get("Municipio") or "-")),
                ui.tags.td(str(row.get("UF") or "-")),
                ui.tags.td(_alert_badge(row.get("Alerta"), row.get("severity_hex"))),
                ui.tags.td(_format_number(row.get("HI (°C)") or row.get("HI (C)"), 1)),
                ui.tags.td(_format_number(row.get("Excesso (%)"), 1)),
                ui.tags.td(str(row.get("Dias") or "-")),
            )
        )
    return ui.tags.div(
        ui.tags.table(
            ui.tags.thead(
                ui.tags.tr(
                    ui.tags.th("Cód. IBGE"),
                    ui.tags.th("Município"),
                    ui.tags.th("UF"),
                    ui.tags.th("Alerta"),
                    ui.tags.th("HI (°C)"),
                    ui.tags.th("Excesso (%)"),
                    ui.tags.th("Dias"),
                )
            ),
            ui.tags.tbody(*rows),
            class_="sacs-table home-alerts-table",
        ),
        class_="home-alerts-table-wrap",
    )


def _explore_context_view(
    explore: dict[str, Any] | None,
    meta: dict[str, Any] | None,
) -> ui.Tag:
    if not explore and not meta:
        return ui.tags.p("Contexto de dados não encontrado.", class_="empty-state")
    muni = (meta or {}).get("analysis_municipio") or {}
    sources = "IBGE; Simulados a partir de dados reais do INMET e DataSUS"
    return ui.tags.div(
        ui.tags.div(
            ui.tags.span("Município de análise", class_="section-label"),
            ui.tags.h2(
                f"{muni.get('nome', 'Município')}/{muni.get('uf', '-')}",
                class_="analysis-title",
            ),
            ui.tags.p(
                "População: "
                f"{_format_number(muni.get('populacao'))} | "
                "óbitos/dia médios: "
                f"{_format_number(muni.get('obitos_dia_media'), 2)}",
                class_="analysis-copy",
            ),
        ),
        ui.tags.div(
            ui.tags.span("Período", class_="analysis-chip"),
            ui.tags.strong(_format_month_range((explore or {}).get("date_range") or (meta or {}).get("date_range"))),
        ),
        ui.tags.div(
            ui.tags.span("MMT", class_="analysis-chip"),
            ui.tags.strong(f"{_format_number((explore or {}).get('mmt') or (meta or {}).get('mmt'), 1)} °C"),
        ),
        ui.tags.div(
            ui.tags.span("Fontes", class_="analysis-chip"),
            ui.tags.strong(str(sources)),
        ),
        class_="analysis-header explore-context",
    )


def _explore_kpis_view(explore: dict[str, Any] | None) -> ui.Tag:
    if not explore:
        return ui.tags.p("Dados de exploração não encontrados.", class_="empty-state")
    sus = explore.get("sus") or {}
    max_severity = explore.get("max_severity") or {}
    return ui.layout_columns(
        _kpi_card("Período", _format_date_range(explore.get("date_range")), "#3B82F6"),
        _kpi_card("Total de óbitos", _format_number(sus.get("total_obitos")), "#EF4444"),
        _kpi_card(
            "Total de internações",
            _format_number(sus.get("total_internacoes")),
            "#F97316",
        ),
        _kpi_card(
            "Maior alerta",
            str(max_severity.get("severity_label") or "-"),
            str(max_severity.get("severity_hex") or "#00CC6A"),
        ),
        col_widths=[3, 3, 3, 3],
    )


def _climate_var_label(name: str) -> str:
    labels = {
        "temperatura_media": "Temperatura média (°C)",
        "temperature_mean": "Temperatura média (°C)",
        "temperatura_min": "Temperatura mínima (°C)",
        "temperature_min": "Temperatura mínima (°C)",
        "temperatura_max": "Temperatura máxima (°C)",
        "temperature_max": "Temperatura máxima (°C)",
        "umidade_media": "Umidade relativa (%)",
        "humidity_mean": "Umidade relativa (%)",
        "precipitacao_mm": "Precipitação (mm)",
        "precipitation_mm": "Precipitação (mm)",
        "radiacao_kj_m2": "Radiação solar (kJ/m²)",
        "radiation_kj_m2": "Radiação solar (kJ/m²)",
        "heat_index": "Índice de calor — HI (°C)",
        "excess_mort_pct": "Excesso de óbitos (%)",
    }
    return labels.get(name, name.replace("_", " ").capitalize())


def _explore_climate_table_view(explore: dict[str, Any] | None) -> ui.Tag:
    clima = (explore or {}).get("clima") or {}
    if not clima:
        return ui.tags.p("Resumo climático não encontrado.", class_="empty-state")
    rows = []
    stat_cols = [
        ("mean", "Média"),
        ("std", "Desvio"),
        ("min", "Mín"),
        ("p05", "p05"),
        ("p50", "Mediana"),
        ("p95", "p95"),
        ("max", "Máx"),
    ]
    for name, stats in clima.items():
        rows.append(
            ui.tags.tr(
                ui.tags.th(_climate_var_label(str(name))),
                *[ui.tags.td(_format_number((stats or {}).get(key), 2)) for key, _ in stat_cols],
            )
        )
    return ui.tags.table(
        ui.tags.thead(
            ui.tags.tr(
                ui.tags.th("Variável"),
                *[ui.tags.th(label) for _, label in stat_cols],
            )
        ),
        ui.tags.tbody(*rows),
        class_="sacs-table explore-summary-table",
    )


def _analysis_header_view(meta: dict[str, Any] | None) -> ui.Tag:
    return _explore_context_view(None, meta)


def _attributable_cards_view(meta: dict[str, Any] | None) -> ui.Tag:
    attributable = (meta or {}).get("attributable") or {}
    if not attributable:
        return ui.tags.p("Carga atribuível não encontrada.", class_="empty-state")

    an_detail = (
        "IC 95%: "
        f"{_format_number(attributable.get('an_lo'))} a "
        f"{_format_number(attributable.get('an_hi'))}"
        if attributable.get("an_lo") is not None and attributable.get("an_hi") is not None
        else None
    )
    af_detail = (
        "IC 95%: "
        f"{_format_percent(attributable.get('af_lo'))} a "
        f"{_format_percent(attributable.get('af_hi'))}"
        if attributable.get("af_lo") is not None and attributable.get("af_hi") is not None
        else None
    )
    return ui.layout_columns(
        _kpi_card_detail("AN total", _format_number(attributable.get("an")), "#A855F7", an_detail),
        _kpi_card_detail("AF", _format_percent(attributable.get("af")), "#3B82F6", af_detail),
        _kpi_card_detail(
            "AN calor",
            _format_number(attributable.get("an_heat")),
            "#EF4444",
            "valor pontual",
        ),
        _kpi_card_detail(
            "AN frio",
            _format_number(attributable.get("an_cold")),
            "#00CC6A",
            "valor pontual",
        ),
        col_widths=[3, 3, 3, 3],
    )


HOW_TO = {
    "explore_climate": [
        "A tabela resume a distribuição das variáveis climáticas usadas na análise. Leia a mediana como o valor típico; mínimos e máximos indicam eventos menos frequentes.",
        "Temperatura média diária (°C): principal exposição dos modelos de clima e saúde. Um município com maior amplitude térmica ou extremos mais altos tende a exigir atenção especial.",
        "HI (Índice de Calor, °C): combina temperatura do ar e umidade relativa para estimar como o organismo humano percebe o calor. Valores acima de 40 °C indicam risco elevado à saúde, independentemente da temperatura seca.",
        "Excesso de óbitos (%): estimativa do aumento percentual na mortalidade associado à exposição térmica em relação à mortalidade esperada em condições de temperatura moderada.",
    ],
    "explore_forecast": [
        "O gráfico mostra como a incerteza da previsão muda conforme o horizonte aumenta. Em geral, previsões para os próximos dias são mais estáveis que previsões mais distantes.",
        "Use a curva como leitura operacional: quando a incerteza cresce, alertas baseados em D+5 a D+7 devem ser interpretados com mais cautela que alertas de curto prazo.",
    ],
    "raw_bins": [
        "Cada ponto agrupa dias com temperatura média parecida e mostra a média de óbitos diários nesse grupo. É uma leitura exploratória: ajuda a enxergar o formato bruto da relação antes do modelo estatístico.",
        "A linha vertical MMT aparece na legenda e marca a temperatura de mortalidade mínima. Pontos à direita indicam dias mais quentes que essa referência; pontos à esquerda indicam dias mais frios.",
    ],
    "surface": [
        "A superfície DLNM cruza duas dimensões: temperatura no eixo horizontal e defasagem, em dias, no eixo vertical. A cor representa o risco relativo (RR): valores acima de 1 indicam risco maior que a referência.",
        "A linha vertical MMT marca a temperatura de menor mortalidade. Ao olhar uma coluna de temperatura, observe em quais lags o risco aumenta; isso indica se o efeito aparece no mesmo dia ou se persiste nos dias seguintes.",
    ],
    "lag0": [
        "Este gráfico mostra o efeito imediato da temperatura, no mesmo dia da exposição. A curva indica como o risco relativo muda quando a temperatura se afasta da MMT.",
        "A linha horizontal RR=1 representa ausência de aumento de risco. A linha vertical MMT é a referência de menor mortalidade; quanto mais a curva sobe longe dela, maior o excesso relativo estimado.",
    ],
    "cumulative": [
        "Aqui o risco é acumulado de 0 a 21 dias após a exposição. Essa leitura é útil porque eventos de calor ou frio podem produzir impacto distribuído ao longo de vários dias, não apenas no dia do evento.",
        "A linha vertical MMT marca a referência de menor mortalidade. Quando houver linha de calor extremo, ela indica o percentil alto usado para resumir o efeito de calor intenso.",
    ],
    "lag_extreme": [
        "Este gráfico fixa uma temperatura de calor extremo e mostra como o risco relativo evolui nos dias seguintes. O eixo horizontal é o lag: lag 0 é o próprio dia, lag 1 é o dia seguinte, e assim por diante.",
        "Picos nos primeiros lags indicam efeito rápido; valores elevados por vários dias sugerem persistência do impacto. A linha RR=1 ajuda a separar ausência de aumento de risco de excesso relativo.",
    ],
    "validation": [
        "Este gráfico compara a curva ajustada pelo DLNM com uma curva de referência da base de validação. O objetivo é verificar se o modelo recupera o formato geral da relação temperatura-risco.",
        "A linha vertical MMT deve ficar próxima do ponto de menor risco. Diferenças grandes entre as curvas indicam que o ajuste ainda pode estar distorcendo a escala ou o formato da associação.",
    ],
    "attributable": [
        "AN é o número de óbitos atribuíveis à temperatura no período analisado. AF é a fração atribuível, ou seja, a proporção do total de óbitos associada à exposição térmica.",
        "AN calor e AN frio separam a contribuição dos dias acima e abaixo da MMT. Nesta versão, esses dois campos aparecem como estimativas pontuais, sem intervalo de confiança.",
    ],
}


def _chart_card(title: str, output_id: str, helper_key: str, full: bool = False) -> ui.Tag:
    class_name = "chart-card full" if full else "chart-card"
    extra: list[Any] = []
    if helper_key == "surface":
        extra.append(
            ui.tags.div(
                ui.tags.span(class_="reference-line reference-line-mmt"),
                ui.tags.span("MMT (menor mortalidade)"),
                class_="reference-legend",
            )
        )
    return ui.card(
        ui.card_header(title),
        ui.output_ui(output_id),
        *extra,
        _how_to(HOW_TO[helper_key]),
        class_=class_name,
    )


def _explore_page() -> ui.Tag:
    return ui.tags.div(
        _filter_bar("explore"),
        ui.output_ui("explore_context"),
        ui.output_ui("explore_kpis"),
        ui.layout_columns(
            ui.card(
                ui.card_header("Tabela 2 - Clima e meteorologia"),
                ui.output_ui("explore_climate_table"),
                _how_to(HOW_TO["explore_climate"]),
                class_="explore-card",
            ),
            ui.card(
                ui.card_header("Gráfico 1 - Ciclo sazonal"),
                ui.output_ui("explore_seasonality"),
                class_="explore-card",
            ),
            col_widths=[6, 6],
        ),
        ui.layout_columns(
            ui.card(
                ui.card_header("Gráfico 2 - Previsão da temperatura para os próximos 7 dias (c/ banda de IC)"),
                ui.output_ui("explore_forecast_temperature"),
                _how_to(HOW_TO["explore_forecast"]),
                class_="explore-card",
            ),
            ui.card(
                ui.card_header(
                    "Gráfico 3 - Previsão do Índice de calor (HI) e Excesso de óbitos (%) para os próximos 7 dias"
                ),
                ui.output_ui("explore_forecast_heat_excess"),
                _how_to(HOW_TO["explore_forecast"]),
                class_="explore-card",
            ),
            col_widths=[6, 6],
        ),
        class_="analysis-page explore-page",
    )


def _analysis_page() -> ui.Tag:
    return ui.tags.div(
        ui.navset_pill(
            ui.nav_panel(
                "DLNM",
                ui.output_ui("analysis_context_dlnm"),
                ui.tags.div(
                    _chart_card(
                        "Gráfico 4 - Óbitos médios diários pela temperatura média",
                        "dlnm_raw_bins",
                        "raw_bins",
                    ),
                    _chart_card(
                        "Gráfico 5 - Risco relativo (RR) de acordo com o lag (dias) pela temperatura média (°C)",
                        "dlnm_surface",
                        "surface",
                    ),
                    _chart_card(
                        "Gráfico 6 - Risco relativo (RR) imediato pela temperatura média (°C)",
                        "dlnm_lag0",
                        "lag0",
                    ),
                    _chart_card(
                        "Gráfico 7 - Risco relativo (RR) cumulativo pela temperatura média (°C) de 0 a 21 dias",
                        "dlnm_cumulative",
                        "cumulative",
                    ),
                    _chart_card(
                        "Gráfico 8 - Risco relativo (RR) ao longo dos dias no calor extremo",
                        "dlnm_lag_extreme",
                        "lag_extreme",
                    ),
                    _chart_card(
                        "Gráfico 9 - Comparação do DLNM ajustado vs curva verdadeira",
                        "dlnm_validation",
                        "validation",
                    ),
                    class_="analysis-grid",
                ),
                value="dlnm",
            ),
            ui.nav_panel(
                "HHWS",
                ui.output_ui("analysis_context_hhws"),
                ui.layout_columns(
                    ui.div(
                        ui.card(
                            ui.card_header("Carga atribuível"),
                            ui.output_ui("attributable_cards"),
                            _how_to(HOW_TO["attributable"]),
                            class_="analysis-section-card",
                        ),
                        ui.card(
                            ui.card_header("Classificador HHWS"),
                            ui.output_ui("evaluation_metrics"),
                            class_="analysis-section-card hhws-section",
                        ),
                    ),
                    ui.div(
                        ui.card(
                            ui.card_header("Explicações"),
                            _hhws_explanation(),
                            class_="analysis-section-card",
                        ),
                        ui.card(
                            ui.card_header("Matriz de contingência"),
                            ui.output_ui("confusion_matrix"),
                            class_="analysis-section-card eval-matrix-wrap",
                        ),
                    ),
                    col_widths=[8, 4],
                ),
                value="hhws",
            ),
            id="analysis_tab",
            selected="dlnm",
            header=_filter_bar("analysis"),
        ),
        class_="analysis-page",
    )


def _hhws_explanation() -> ui.Tag:
    return ui.tags.div(
        ui.tags.p(
            "O HHWS compara os alertas emitidos pelo sistema com eventos observados já "
            "preparados na base de análise. O painel não recalcula esse critério: ele lê a "
            "matriz e as métricas prontas do banco.",
            class_="analysis-copy",
        ),
        ui.tags.p(
            "A matriz de confusão cruza Alerta sim/não com Evento observado/Sem evento. "
            "TP é alerta emitido e evento observado; FP é alerta emitido sem evento; "
            "FN é ausência de alerta com evento observado; TN é ausência de alerta e de evento.",
            class_="analysis-copy",
        ),
        ui.tags.ul(
            ui.tags.li("Sensibilidade = TP / (TP + FN): proporção de eventos de calor que o sistema detectou corretamente. Alta sensibilidade significa que o sistema perde poucos eventos reais."),
            ui.tags.li("Especificidade = TN / (TN + FP): proporção de dias sem evento em que o sistema não emitiu alerta falso. Alta especificidade reduz os alarmes desnecessários."),
            ui.tags.li(
                "PPV (Valor Preditivo Positivo) = TP / (TP + FP): de cada 100 alertas emitidos, quantos "
                "corresponderam a um evento real. PPV = 0,65 significa que 65% dos alertas foram confirmados."
            ),
            ui.tags.li(
                "PSS (Peirce Skill Score) = Sensibilidade − (1 − Especificidade): mede a habilidade geral "
                "do classificador descontando o acerto por acaso. PSS = 1 é classificação perfeita; "
                "PSS = 0 equivale a não ter habilidade (aleatório); valores negativos indicam pior desempenho que aleatório."
            ),
            class_="hhws-explanation-list",
        ),
        ui.tags.p(
            "Os alvos exibidos nos cards são referências operacionais para leitura rápida, "
            "não intervalos de confiança. O schema atual não informa o limiar usado para "
            "definir evento observado; esse critério é definido na geração dos dados sintéticos.",
            class_="analysis-copy",
        ),
        class_="hhws-explanation",
    )


def _developer_card(person: dict[str, str | None]) -> ui.Tag:
    links = []
    if person.get("github"):
        links.append(
            ui.tags.a("GitHub", href=person["github"], target="_blank", rel="noopener")
        )
    if person.get("linkedin"):
        links.append(
            ui.tags.a("LinkedIn", href=person["linkedin"], target="_blank", rel="noopener")
        )
    return ui.tags.div(
        ui.tags.h4(str(person["name"])),
        ui.tags.p(str(person["role"]), class_="developer-role"),
        ui.tags.p(str(person["institution"]), class_="developer-institution"),
       # ui.tags.p(str(person["bio"]), class_="developer-bio"),
        ui.tags.div(*links, class_="developer-links") if links else None,
        class_="developer-card",
    )


def _logo_item(name: str, filename: str, class_name: str = "supporter-logo") -> ui.Tag:
    if not (ASSETS_DIR / "logos" / filename).exists():
        return ui.tags.span(
            ui.tags.span(name, class_="logo-fallback"),
            class_=class_name,
        )
    return ui.tags.span(
        ui.tags.img(
            src=f"assets/logos/{filename}",
            alt=name,
        ),
        class_=class_name,
    )


def _brand_title() -> ui.Tag:
    return ui.tags.span(
        ui.tags.img(
            src="assets/logos/climasuslogo.png",
            alt="ClimaSUS",
            class_="brand-logo",
            onerror="this.style.display='none';",
        ),
        ui.tags.span("Sistema de Alerta de Clima e Saúde (SACS) - Amazônia", class_="brand-name"),
        class_="brand-title",
    )


def _footer() -> ui.Tag:
    logos = ui.tags.div(
        *[_logo_item(name, filename) for name, filename in SUPPORTER_LOGOS],
        class_="footer-logos",
    )
    copy = ui.tags.div(
        ui.tags.p(
            "Este painel é parte do projeto ",
            ui.tags.a(
                "ClimaSUS",
                href="https://climasus.github.io/",
                target="_blank",
                rel="noopener",
                class_="footer-link",
            ),
            class_="footer-copy",
        ),
        ui.tags.p(
            "Contato, reportar bugs ou sugestões: ",
            ui.tags.a(
                "clique aqui",
                href="https://forms.gle/2rhXA1hJRoRmHLfr9",
                target="_blank",
                rel="noopener",
                class_="footer-link",
            ),
            class_="footer-copy footer-contact",
        ),
        class_="footer-text",
    )
    return ui.tags.div(copy, logos, class_="app-footer")


def _melhorias_page() -> ui.Tag:
    items = [
        "Revisão textual e padronização linguística",
        "Revisão técnica",
        "Otimizações de desempenho",
        "Melhorias na identidade visual",
        "Aplicação de dados reais",
        "Aprimorar a didática nas seções 'Como interpretar' dos gráficos",
        "Novas páginas de exploração e análise dos dados",
        "Demais sugestões dos usuários",
    ]
    return ui.tags.div(
        ui.tags.section(
            ui.tags.div(
                ui.tags.span("Desenvolvimento", class_="section-label"),
                ui.tags.h2("Futuras Melhorias", class_="about-title"),
                ui.tags.p(
                    "O SACS-Amazônia está em desenvolvimento ativo. "
                    "As funcionalidades listadas abaixo estão planejadas para as próximas versões.",
                    class_="about-placeholder",
                ),
                class_="about-intro",
            ),
            ui.tags.div(
                ui.tags.h3("Implementações previstas"),
                ui.tags.ul(*[ui.tags.li(item) for item in items], class_="melhorias-list"),
                class_="melhorias-block",
            ),
            ui.tags.div(
                ui.tags.h3("Contribua"),
                ui.tags.p(
                    "Encontrou um bug? Tem uma sugestão de melhoria? "
                    "Sua opinião é fundamental para o desenvolvimento do sistema.",
                    class_="about-placeholder",
                ),
                ui.tags.a(
                    "Reportar bug ou enviar sugestão",
                    href="https://forms.gle/2rhXA1hJRoRmHLfr9",
                    target="_blank",
                    rel="noopener",
                    class_="btn-feedback",
                ),
                class_="melhorias-block",
            ),
            class_="about-page",
        )
    )


def _about_page() -> ui.Tag:
    return ui.tags.div(
        ui.tags.section(
            ui.tags.div(
                ui.tags.span("Sobre o painel", class_="section-label"),
                ui.tags.h2("SACS-Amazônia", class_="about-title"),
                ui.tags.p(
                    "O Painel SACS-Amazônia é parte do projeto ClimaSUS.",
                    class_="about-placeholder",
                ),
                ui.tags.a(
                    "Ver página do projeto ClimaSUS",
                    href="https://climasus.github.io/",
                    target="_blank",
                    rel="noopener",
                    class_="project-link",
                ),
                class_="about-intro",
            ),
            ui.tags.div(
                ui.tags.div(
                    ui.tags.h3("Desenvolvedores"),
                    ui.tags.div(
                        *[_developer_card(person) for person in PROJECT_DEVELOPERS],
                        class_="developer-grid",
                    ),
                    class_="about-block",
                ),
                ui.tags.div(
                    ui.tags.h3("Apoiadores"),
                    ui.tags.p("Participam e apoiam este projeto", class_="about-placeholder"),
                    ui.tags.div(
                        *[_logo_item(name, filename, class_name="about-logo") for name, filename in SUPPORTER_LOGOS],
                        class_="about-logos",
                    ),
                    class_="about-block",
                ),
                class_="about-grid",
            ),
            class_="about-page",
        )
    )


# MVP / synthetic-data notice shown once per browser session (gated by sessionStorage).
# Pure client-side: a Bootstrap 5 modal (bundled by Shiny) + a small script. No server
# logic, so it never touches the websocket and survives page reloads within a session.
_MVP_NOTICE_MODAL = ui.HTML(
    """
<div class="modal fade" id="sacsMvpNotice" tabindex="-1" aria-labelledby="sacsMvpNoticeTitle"
     aria-hidden="true" data-bs-backdrop="static" data-bs-keyboard="false">
  <div class="modal-dialog modal-dialog-centered">
    <div class="modal-content">
      <div class="modal-header">
        <h5 class="modal-title" id="sacsMvpNoticeTitle">Aviso de Versão MVP e Dados Sintéticos</h5>
        <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Fechar"></button>
      </div>
      <div class="modal-body">
        <p>Bem-vindo à versão inicial desta plataforma. Este site é um Produto Mínimo Viável (MVP).</p>
        <p>Para fins de validação e testes, informamos que todos os dados aqui presentes são
        <strong>sintéticos</strong>. Eles foram gerados artificialmente e não correspondem a
        métricas, informações espaciais ou eventos reais. Nenhuma análise ou decisão deve ser
        fundamentada nas informações exibidas nesta versão.</p>
        <p>Consulte a página <strong>Futuras Melhorias</strong> no menu para acompanhar o que está
        sendo desenvolvido. Para reportar bugs ou enviar sugestões, utilize o
        <a href="https://forms.gle/2rhXA1hJRoRmHLfr9" target="_blank" rel="noopener">formulário de feedback</a>.</p>
      </div>
      <div class="modal-footer">
        <button type="button" class="btn btn-primary" data-bs-dismiss="modal">Entendi</button>
      </div>
    </div>
  </div>
</div>
"""
)

# Show the modal once per session. Retries briefly until Bootstrap's JS is loaded.
_MVP_NOTICE_SCRIPT = ui.tags.script(
    """
(function () {
  var KEY = 'sacs_mvp_notice_seen';
  function seen() { try { return sessionStorage.getItem(KEY); } catch (e) { return false; } }
  function mark() { try { sessionStorage.setItem(KEY, '1'); } catch (e) {} }
  function tryShow(n) {
    if (seen()) return;
    var el = document.getElementById('sacsMvpNotice');
    if (el && typeof bootstrap !== 'undefined' && bootstrap.Modal) {
      bootstrap.Modal.getOrCreateInstance(el).show();
      mark();
      return;
    }
    if (n > 0) { setTimeout(function () { tryShow(n - 1); }, 200); }
  }
  window.addEventListener('load', function () { tryShow(15); });
})();
"""
)


# Non-blocking informational panel shown once per session (bottom-right corner).
# Delayed 2 s so it appears after the MVP modal without competing for attention.
_INFO_PANEL_HTML = ui.HTML(
    """
<div id="sacsInfoPanel" class="sacs-info-panel" style="display:none" aria-label="Sobre o sistema">
  <div class="sacs-info-panel-header">
    <span class="sacs-info-panel-title">Sobre o sistema</span>
    <button class="sacs-info-panel-close" id="sacsInfoPanelClose" aria-label="Fechar">&#x2715;</button>
  </div>
  <div class="sacs-info-panel-body">
    <p>O <strong>SACS</strong> (Sistema de Monitoramento e Alerta de Ondas de Calor) monitora
    condições climáticas extremas em todo o Brasil, com atenção especial à Amazônia Legal.</p>
    <p>Integrando dados de temperatura, Índice de Calor (HI) e risco de mortalidade, o sistema
    gera alertas por município com horizonte de previsão de até 7 dias, estimando as consequências
    na saúde da população brasileira.</p>
    <p>Desenvolvido pela <strong>Fiocruz Rondônia</strong> e pelo <strong>INCT Conexão</strong>,
    é parte do projeto ClimaSUS.</p>
  </div>
</div>
"""
)

_INFO_PANEL_SCRIPT = ui.tags.script(
    ui.HTML(
        """
(function () {
  var KEY = 'sacs_info_panel_seen';
  function seen() { try { return sessionStorage.getItem(KEY); } catch (e) { return false; } }
  function mark() { try { sessionStorage.setItem(KEY, '1'); } catch (e) {} }
  function tryShow(n) {
    if (seen()) return;
    var panel = document.getElementById('sacsInfoPanel');
    var btn = document.getElementById('sacsInfoPanelClose');
    if (panel && btn) {
      panel.style.display = 'block';
      mark();
      btn.addEventListener('click', function () { panel.style.display = 'none'; });
      return;
    }
    if (n > 0) { setTimeout(function () { tryShow(n - 1); }, 200); }
  }
  window.addEventListener('load', function () { setTimeout(function () { tryShow(15); }, 2000); });
})();
"""
    )
)


# Plotly charts as static HTML instead of ipywidgets widgets: drops the per-chart widget
# runtime so the análise/explorar charts load faster. plotly.js loads once via Shiny's
# bundled requirejs (define.amd is falsy here, so plotly attaches to window.Plotly); each
# chart polls for that global and draws with Plotly.newPlot. The HOME map keeps a
# FigureWidget (it mutates z-values live), so render_widget/output_widget stay imported.
_PLOTLY_CDN_NOEXT = "https://cdn.plot.ly/plotly-3.1.0.min"  # requirejs appends .js
_PLOTLY_CONFIG = {"displayModeBar": False, "responsive": True}

_PLOTLY_REQUIRE_SCRIPT = ui.tags.script(
    ui.HTML(
        "if(window.requirejs){requirejs.config({paths:{plotly:'" + _PLOTLY_CDN_NOEXT + "'}});}"
    )
)


def _plotly_ui(fig: go.Figure) -> ui.Tag:
    height = int(getattr(fig.layout, "height", None) or 420)
    div_id = "plt-" + uuid.uuid4().hex
    spec = fig.to_json()
    script = (
        "(function(){var s=" + spec + ";var c=" + json.dumps(_PLOTLY_CONFIG) + ";"
        "function draw(n){var e=document.getElementById('" + div_id + "');if(!e)return;"
        "if(window.Plotly&&window.Plotly.newPlot){window.Plotly.newPlot(e,s.data,s.layout,c);return;}"
        "if(typeof require==='function'){try{require(['plotly'],function(){},function(){});}catch(_){}}"
        "if(n>0){setTimeout(function(){draw(n-1);},150);}}"
        "draw(40);})();"
    )
    return ui.div(
        ui.HTML('<div id="' + div_id + '" style="min-height:' + str(height) + 'px"></div>'),
        ui.tags.script(ui.HTML(script)),
        class_="plotly-static",
    )


def _render_plotly(fn):
    """Wrap a figure-returning function into a render.ui that emits static Plotly HTML."""

    @render.ui
    @functools.wraps(fn)
    def _wrapped():
        fig = fn()
        return _plotly_ui(fig) if fig is not None else None

    return _wrapped


def _app_header() -> ui.TagList:
    """Page head assets. The maplibre engine also loads the vendored map libs + init JS."""
    items: list[Any] = [
        ui.tags.link(rel="icon", type="image/png", href="assets/icons/favicon-16x16.png"),
        ui.tags.link(rel="preconnect", href="https://fonts.googleapis.com"),
        ui.tags.link(rel="preconnect", href="https://fonts.gstatic.com", crossorigin=""),
        ui.tags.link(
            rel="stylesheet",
            href=(
                "https://fonts.googleapis.com/css2?"
                "family=Space+Grotesk:wght@400;500;600;700;800&"
                "family=Inter:wght@400;500;600;700;800;900&display=swap"
            ),
        ),
        ui.include_css(PANEL_DIR / "www" / "forest_canopy.css"),
    ]
    if MAP_ENGINE == "maplibre":
        vendor = PANEL_DIR / "www" / "vendor"
        items += [
            ui.include_css(vendor / "maplibre-gl.css"),
            ui.tags.script(
                f"window.SACS_PMTILES_URL={json.dumps(SETTINGS.pmtiles_url)};"
                f"window.SACS_MAP_BASEMAP={json.dumps(SETTINGS.map_basemap)};"
            ),
            ui.include_js(vendor / "maplibre-gl.js"),
            ui.include_js(vendor / "pmtiles.js"),
            ui.include_js(PANEL_DIR / "www" / "sacs_map.js"),
        ]
    items += [_PLOTLY_REQUIRE_SCRIPT, _MVP_NOTICE_MODAL, _MVP_NOTICE_SCRIPT, _INFO_PANEL_HTML, _INFO_PANEL_SCRIPT]
    return ui.TagList(*items)


def _home_map() -> ui.Tag:
    """The Home map area: a MapLibre mount div, or the Plotly widget output."""
    if MAP_ENGINE == "maplibre":
        inner = ui.div(id="sacs-maplibre", class_="sacs-maplibre")
    else:
        inner = output_widget("alerts_map", fill=True, fillable=True)
    return ui.div(inner, class_="map-shell home-map")


def _home_map_page() -> ui.Tag:
    return ui.tags.div(
        ui.layout_columns(
            ui.div(
                _home_map(),
                class_="home-left",
            ),
            ui.div(
                ui.input_select(
                    "forecast_horizon",
                    ui.tags.span(
                        "Previsão (1–7 dias) ",
                        _help_icon(
                            "D+1 = amanhã, D+2 = daqui a dois dias, e assim por diante. "
                            "O mapa exibe os alertas previstos para o dia selecionado, "
                            "com base nos modelos de previsão climática."
                        ),
                    ),
                    FORECAST_CHOICES,
                    selected="1",
                ),
                ui.tags.div(
                    ui.tags.div(
                        ui.h3("Legenda"),
                        _severity_legend(),
                        class_="home-side-card",
                    ),
                    ui.tags.div(
                        ui.h3("Resumo"),
                        ui.output_ui("snapshot_note"),
                        ui.output_ui("summary_kpis"),
                        class_="home-side-card",
                    ),
                    class_="home-side-grid",
                ),
                ui.tags.div(
                    ui.h3("Municípios críticos"),
                    ui.output_ui("home_top_municipalities"),
                    class_="home-side-card home-critical-card",
                ),
                class_="home-right",
            ),
            col_widths=[8, 4],
        ),
        class_="home-map-page",
    )


def _home_table_page() -> ui.Tag:
    uf_choices, muni_choices, selected_uf, selected_muni = _initial_filter_choices()
    muni_choices = {"Todos": "Todos", **muni_choices}
    return ui.tags.div(
        ui.tags.div(
            ui.tags.span("Selecione o estado e/ou município", class_="home-filter-title"),
            ui.layout_columns(
                ui.input_select("uf_filter", "Estados", uf_choices, selected=selected_uf),
                ui.input_select("home_table_muni", "Município", muni_choices, selected=selected_muni),
                col_widths=[3, 4],
            ),
            class_="home-table-filters",
        ),
        ui.layout_columns(
            ui.div(ui.output_ui("home_alerts_table"), class_="muni-table-wrap"),
            col_widths=[12],
        ),
        class_="home-table-page",
    )


def _home_page() -> ui.Tag:
    return ui.tags.div(
        ui.navset_pill(
            ui.nav_panel("MAPA", _home_map_page(), value="mapa"),
            ui.nav_panel("TABELA - municípios", _home_table_page(), value="tabela"),
            id="home_tab",
            selected="mapa",
        ),
        class_="home-page",
    )


# --------------------------------------------------------------------------- #
# UI
# --------------------------------------------------------------------------- #
app_ui = ui.page_navbar(
    ui.nav_panel(
        "Home",
        _home_page(),
        value="home",
    ),
    ui.nav_panel(
        "Explorar dados",
        _explore_page(),
        value="explorar",
    ),
    ui.nav_panel(
        "Análise",
        _analysis_page(),
        value="analise",
    ),
    ui.nav_panel(
        "Futuras Melhorias",
        _melhorias_page(),
        value="melhorias",
    ),
    ui.nav_panel(
        "Sobre",
        _about_page(),
        value="sobre",
    ),
    title=_brand_title(),
    id="main_nav",
    header=_app_header(),
    footer=_footer(),
    fillable=True,
)


# --------------------------------------------------------------------------- #
# Server
# --------------------------------------------------------------------------- #
def server(input, output, session):
    selected_municipality_code = reactive.Value(None)

    def page_active(name: str) -> bool:
        return input.main_nav() == name

    @reactive.calc
    def alert_records() -> list[AlertRecord]:
        if SETTINGS.map_autorefresh_seconds > 0:
            reactive.invalidate_later(SETTINGS.map_autorefresh_seconds)
        return _alert_records()

    @reactive.calc
    def alerts_df() -> pd.DataFrame:
        return _alerts_frame(alert_records())

    @reactive.calc
    def municipality_summary_all() -> pd.DataFrame:
        return _municipality_summary(alerts_df())

    @reactive.calc
    def municipality_by_code() -> dict[str, dict[str, str]]:
        summary = municipality_summary_all()
        if summary.empty:
            return {}
        return {
            str(row.Codigo): {"name": str(row.Municipio), "uf": str(row.UF)}
            for row in summary.itertuples()
        }

    @reactive.calc
    def municipality_summary_filtered() -> pd.DataFrame:
        summary = municipality_summary_all()
        uf = input.uf_filter()
        if uf not in (None, "Todas") and not summary.empty:
            summary = summary[summary["UF"] == uf]
        return summary.reset_index(drop=True)

    @reactive.calc
    def map_geometries() -> dict[str, Any]:
        return _scoped_geometries(alerts_df())

    @reactive.calc
    def snapshot_date() -> dt.date | None:
        return _snapshot_date(alerts_df(), int(input.forecast_horizon()))

    @reactive.calc
    def snapshot_records() -> list[AlertRecord]:
        return _snapshot_records(alert_records(), snapshot_date())

    @reactive.calc
    def eval_df() -> pd.DataFrame:
        df = alerts_df()
        if df.empty:
            return df
        uf = input.analysis_uf()
        muni = input.analysis_muni()
        if uf not in (None, "Todas"):
            df = df[df["uf"] == uf]
        if muni not in (None, "Todos"):
            df = df[df["municipality_code"] == muni]
        return df

    @reactive.calc
    def hhws_metrics() -> dict | None:
        if data_mode() == "v2":
            scope_type, scope_id = analysis_scope()
            metrics = analysis_store.hhws_metrics(scope_type, scope_id)
            if metrics is not None:
                return metrics
        df = eval_df()
        if df.empty:
            return None
        predicted = (df["severity_rank"] >= SEVERITY_ORDER["yellow"]).tolist()
        observed = (df["excess_mort_pct"] > 10).tolist()
        return hhws.evaluate_hhws(predicted, observed)

    @reactive.calc
    def data_mode() -> str:
        return analysis_store.data_mode()

    @reactive.calc
    def explore_scope() -> tuple[str, str]:
        return analysis_store.scope_from_filters(input.explore_uf(), input.explore_muni())

    @reactive.calc
    def analysis_scope() -> tuple[str, str]:
        return analysis_store.scope_from_filters(input.analysis_uf(), input.analysis_muni())

    @reactive.calc
    def explore_municipality_code() -> str | None:
        return analysis_store.resolve_municipality_code(input.explore_muni(), input.explore_uf())

    @reactive.calc
    def analysis_municipality_code() -> str | None:
        return analysis_store.resolve_municipality_code(input.analysis_muni(), input.analysis_uf())

    @reactive.calc
    def analysis_meta() -> dict[str, Any] | None:
        return analysis_store.analysis_meta(analysis_municipality_code())

    @reactive.calc
    def explore_meta() -> dict[str, Any] | None:
        return analysis_store.analysis_meta(explore_municipality_code())

    @reactive.calc
    def explore_summary() -> dict[str, Any] | None:
        scope_type, scope_id = explore_scope()
        return analysis_store.explore_summary(scope_type, scope_id)

    # ---- filter / selection wiring ---------------------------------------- #
    def _store_uf_choices() -> list[str]:
        if data_mode() == "v2":
            return analysis_store.available_ufs()
        df = alerts_df()
        return sorted(df["uf"].dropna().unique().tolist()) if not df.empty else analysis_store.available_ufs()

    def _store_muni_choices(uf: str | None, include_all: bool = True) -> dict[str, str]:
        if data_mode() == "v2":
            base = _get_muni_choices_v2(uf)
            choices = {"Todos": "Todos"} if include_all else {}
            choices.update(base)
            return choices
        summary = municipality_summary_all()
        if uf not in (None, "Todas") and not summary.empty:
            summary = summary[summary["UF"] == uf]
        choices = {"Todos": "Todos"} if include_all else {}
        if summary.empty:
            return choices or {"Todos": "Todos"}
        if "municipality_code" in summary.columns:
            choices.update(
                {
                    str(row.municipality_code): f"{row.municipality_name}/{row.uf}"
                    for row in summary.itertuples()
                }
            )
        else:
            choices.update(
                {str(row.Codigo): f"{row.Municipio}/{row.UF}" for row in summary.itertuples()}
            )
        return choices

    @reactive.effect
    def _update_municipality_uf_choices() -> None:
        if not page_active("home"):
            return
        choices = ["Todas", *_store_uf_choices()]
        current = input.uf_filter()
        selected = current if current in choices else _preferred_uf(choices)
        ui.update_select("uf_filter", choices=choices, selected=selected)

    @reactive.effect
    def _update_home_table_muni_choices() -> None:
        if not page_active("home"):
            return
        choices = _store_muni_choices(input.uf_filter())
        current = input.home_table_muni()
        preferred = _preferred_municipality_code(input.uf_filter())
        selected = current if current in choices else preferred
        if selected not in choices:
            selected = "Todos"
        ui.update_select("home_table_muni", choices=choices, selected=selected)

    @reactive.effect
    def _update_explore_uf_choices() -> None:
        if not page_active("explorar"):
            return
        choices = ["Todas", *_store_uf_choices()]
        current = input.explore_uf()
        selected = current if current in choices else _preferred_uf(choices)
        ui.update_select("explore_uf", choices=choices, selected=selected)

    @reactive.effect
    def _update_explore_muni_choices() -> None:
        if not page_active("explorar"):
            return
        choices = _store_muni_choices(input.explore_uf(), include_all=False)
        current = input.explore_muni()
        default_code = _preferred_municipality_code(input.explore_uf())
        selected = current if current in choices else default_code
        if selected not in choices:
            selected = next(iter(choices), None)
        ui.update_select("explore_muni", choices=choices, selected=selected)

    @reactive.effect
    def _update_analysis_uf_choices() -> None:
        if not page_active("analise"):
            return
        choices = ["Todas", *_store_uf_choices()]
        current = input.analysis_uf()
        selected = current if current in choices else _preferred_uf(choices)
        ui.update_select("analysis_uf", choices=choices, selected=selected)

    @reactive.effect
    def _update_analysis_muni_choices() -> None:
        if not page_active("analise"):
            return
        choices = _store_muni_choices(input.analysis_uf(), include_all=False)
        current = input.analysis_muni()
        default_code = _preferred_municipality_code(input.analysis_uf())
        selected = current if current in choices else default_code
        if selected not in choices:
            selected = next(iter(choices), None)
        ui.update_select("analysis_muni", choices=choices, selected=selected)

    @reactive.effect
    def _ensure_selected_municipality() -> None:
        if not page_active("home"):
            return
        summary = municipality_summary_filtered()
        if summary.empty:
            selected_municipality_code.set(None)
            return
        available = {str(code) for code in summary["Codigo"]}
        current = selected_municipality_code()
        if current is not None and current not in available:
            selected_municipality_code.set(None)

    # ---- Home ------------------------------------------------------------- #
    @output
    @render.ui
    def snapshot_note():
        if data_mode() == "v2":
            return ui.tags.p(f"Horizonte D+{int(input.forecast_horizon())}", class_="snapshot-note")
        snap = snapshot_date()
        if snap is None:
            return ui.tags.p("Nenhum alerta disponível.", class_="empty-state")
        return ui.tags.p(f"Previsão para {snap.strftime('%d/%m/%Y')}", class_="snapshot-note")

    @output
    @render.ui
    def summary_kpis():
        summary = analysis_store.home_summary(int(input.forecast_horizon()))
        if summary is not None:
            return ui.tags.div(
                _kpi_card("Municípios", _format_number(summary.get("municipalities")), "#00CC6A"),
                _kpi_card("Alertas", _format_number(summary.get("alerts")), "#F97316"),
                class_="home-summary-grid",
            )
        records = snapshot_records()
        if not records:
            return ui.tags.div(
                _kpi_card("Alertas", "0", geo.SEVERITY_HEX["green"]),
                _kpi_card("Municípios", "0", geo.SEVERITY_HEX["green"]),
                class_="home-summary-grid",
            )
        municipalities = len({r.municipality_code for r in records})
        return ui.tags.div(
            _kpi_card("Alertas", str(len(records)), geo.SEVERITY_HEX["green"]),
            _kpi_card("Municípios", str(municipalities), geo.SEVERITY_HEX["yellow"]),
            class_="home-summary-grid",
        )

    if MAP_ENGINE == "maplibre":
        # Tier 2/3: geometry is served as PMTiles vector tiles and rendered by MapLibre in
        # the browser. The server only pushes a tiny {cod_ibge: hex} payload per snapshot.
        @reactive.effect
        async def _push_map_colors():
            if not input.map_ready():  # gate until the client map has loaded
                return
            payload = analysis_store.home_color_payload(int(input.forecast_horizon()))
            if payload is None:
                payload = _alert_color_payload(snapshot_records())
            await session.send_custom_message("sacs-map-colors", {"colors": payload})

        @reactive.effect
        def _on_map_click():
            code = input.map_clicked_code()
            if not code:
                return
            code = str(code)
            info = municipality_by_code().get(code)
            if info is None:
                muns = analysis_store.municipalities()
                if not muns.empty:
                    rows = muns[muns["municipality_code"] == str(code).zfill(7)]
                    if not rows.empty:
                        row = rows.iloc[0]
                        info = {"name": str(row["municipality_name"]), "uf": str(row["uf"])}
            if info:
                selected_municipality_code.set(code)
                ufs = _store_uf_choices()
                ui.update_select("uf_filter", choices=["Todas", *ufs], selected=info["uf"])

    else:
        # Tier 1: Plotly Choroplethmap. Build geometry ONCE (depends only on map_geometries);
        # initial colors read via isolate so the forecast change does not resend geometry.
        @render_widget
        def alerts_map():
            features = map_geometries()
            with reactive.isolate():
                records = snapshot_records()
            return _build_map(records, features)

        @reactive.effect
        def _recolor_map():
            # On forecast/data change, mutate only the z-values of the existing figure — the
            # heavy GeoJSON is never re-sent. Widget access/mutation is isolated so it does
            # not re-trigger this effect (which would loop and block the event loop).
            features = map_geometries()
            _, z_values = geo.severity_ranks(snapshot_records(), features)
            with reactive.isolate():
                widget = alerts_map.widget
                if widget is None or not getattr(widget, "data", None):
                    return
                with widget.batch_update():
                    widget.data[0].z = z_values

    # ---- Municipios ------------------------------------------------------- #
    @reactive.calc
    def selected_municipality_records() -> list[AlertRecord]:
        code = selected_municipality_code()
        if not code:
            return []
        return list_alerts_for_municipality(str(code))

    @output
    @render.ui
    def selected_muni_badge():
        if not page_active("home"):
            return ui.tags.span("")
        code = selected_municipality_code()
        info = municipality_by_code().get(str(code)) if code else None
        if info is None and code:
            muns = analysis_store.municipalities()
            if not muns.empty:
                rows = muns[muns["municipality_code"] == str(code).zfill(7)]
                if not rows.empty:
                    row = rows.iloc[0]
                    info = {"name": str(row["municipality_name"]), "uf": str(row["uf"])}
        if not info:
            return ui.tags.p("Nenhum município selecionado.", class_="hint")
        return ui.tags.div(
            ui.tags.span("Selecionado", class_="selected-muni-label"),
            ui.tags.strong(f"{info['name']}/{info['uf']}"),
            ui.tags.span(str(code), class_="selected-muni-code"),
            class_="selected-muni",
        )

    @output
    @render.ui
    def home_alerts_table():
        if not page_active("home"):
            return ui.tags.div("")
        df = analysis_store.home_table_alerts(input.uf_filter(), input.home_table_muni())
        if df.empty:
            fallback = analysis_store.home_table(int(input.forecast_horizon()), input.uf_filter())
            if not fallback.empty:
                return _home_alerts_table_view(fallback)
            return _home_alerts_table_view(municipality_summary_filtered())
        return _home_alerts_table_view(df)

    @output
    @render.data_frame
    def muni_table():
        if not page_active("home"):
            return render.DataGrid(
                _municipality_summary(_alerts_frame([])),
                selection_mode="row",
                height="560px",
                width="100%",
            )
        v2_table = analysis_store.home_table(int(input.forecast_horizon()), input.uf_filter())
        if not v2_table.empty:
            return render.DataGrid(
                v2_table,
                selection_mode="row",
                height="560px",
                width="100%",
            )
        return render.DataGrid(
            municipality_summary_filtered(),
            selection_mode="row",
            height="560px",
            width="100%",
        )

    @output
    @render.ui
    def time_series_panel():
        if not page_active("home"):
            return ui.tags.div("")
        return _municipality_series_view(
            selected_municipality_records(),
            selected_municipality_code(),
        )

    @output
    @render.ui
    def home_top_municipalities():
        v2 = analysis_store.home_top_municipalities(int(input.forecast_horizon()))
        if not v2.empty:
            return _home_top_table_view(v2)
        records = snapshot_records()
        if not records:
            return ui.tags.p("Nenhum alerta disponível.", class_="empty-state")
        rows = []
        for rank, record in enumerate(
            sorted(
                records,
                key=lambda item: (
                    SEVERITY_ORDER.get(item.severity.value, -1),
                    item.excess_mort_pct,
                    item.heat_index_c,
                ),
                reverse=True,
            )[:8],
            start=1,
        ):
            rows.append(
                {
                    "rank": rank,
                    "municipality_name": record.municipality_name,
                    "uf": record.uf,
                    "severity_label": SEVERITY_LABELS.get(record.severity.value, record.severity.value),
                    "severity_hex": geo.SEVERITY_HEX.get(record.severity.value, geo.NO_ALERT_HEX),
                    "heat_index_c": record.heat_index_c,
                    "excess_mort_pct": record.excess_mort_pct,
                }
            )
        return _home_top_table_view(pd.DataFrame(rows))

    # ---- Explorar dados --------------------------------------------------- #
    @output
    @render.ui
    def explore_context():
        return _explore_context_view(explore_summary(), explore_meta())

    @output
    @render.ui
    def explore_kpis():
        return _explore_kpis_view(explore_summary())

    @output
    @render.ui
    def explore_climate_table():
        return _explore_climate_table_view(explore_summary())

    @_render_plotly
    def explore_seasonality():
        return analysis_charts.fig_seasonality(explore_summary())

    @_render_plotly
    def explore_forecast_temperature():
        return analysis_charts.fig_forecast_temperature(explore_summary())

    @_render_plotly
    def explore_forecast_heat_excess():
        return analysis_charts.fig_forecast_heat_excess(explore_summary())

    # ---- Analise DLNM ----------------------------------------------------- #
    @output
    @render.ui
    def analysis_context_dlnm():
        return _analysis_header_view(analysis_meta())

    @output
    @render.ui
    def analysis_context_hhws():
        return _analysis_header_view(analysis_meta())

    @output
    @render.ui
    def attributable_cards():
        return _attributable_cards_view(analysis_meta())

    @_render_plotly
    def dlnm_raw_bins():
        return analysis_charts.fig_raw_bins(
            analysis_store.dlnm_raw_bins(analysis_municipality_code()),
            analysis_meta(),
        )

    @_render_plotly
    def dlnm_surface():
        return analysis_charts.fig_rr_surface(
            analysis_store.dlnm_rr_surface(analysis_municipality_code()),
            analysis_meta(),
        )

    @_render_plotly
    def dlnm_lag0():
        return analysis_charts.fig_lag0(
            analysis_store.dlnm_rr_surface(analysis_municipality_code()),
            analysis_meta(),
        )

    @_render_plotly
    def dlnm_cumulative():
        return analysis_charts.fig_cumulative(
            analysis_store.dlnm_rr_cumulative(analysis_municipality_code()),
            analysis_meta(),
        )

    @_render_plotly
    def dlnm_lag_extreme():
        return analysis_charts.fig_lag_at_extreme(
            analysis_store.dlnm_lag_at_extreme(analysis_municipality_code()),
            analysis_meta(),
        )

    @_render_plotly
    def dlnm_validation():
        return analysis_charts.fig_validation(
            analysis_store.dlnm_validation(analysis_municipality_code()),
            analysis_meta(),
        )

    # ---- Analise ---------------------------------------------------------- #
    @output
    @render.ui
    def evaluation_metrics():
        metrics = hhws_metrics()
        if metrics is None:
            return ui.tags.p("Nenhum registro disponível.", class_="empty-state")
        return ui.layout_columns(
            _metric_card("Sensibilidade", metrics["sensitivity"], TARGETS["sensibilidade"]),
            _metric_card("Especificidade", metrics["specificity"], TARGETS["especificidade"]),
            _metric_card("PPV", metrics["ppv"], TARGETS["ppv"]),
            _metric_card("PSS", metrics["pss"], TARGETS["pss"]),
            col_widths=[6, 6, 6, 6],
        )

    @output
    @render.ui
    def confusion_matrix():
        metrics = hhws_metrics()
        if metrics is None:
            return ui.tags.p("Nenhum registro disponível.", class_="empty-state")
        return ui.tags.table(
            ui.tags.thead(
                ui.tags.tr(
                    ui.tags.th(""),
                    ui.tags.th("Evento observado"),
                    ui.tags.th("Sem evento"),
                )
            ),
            ui.tags.tbody(
                ui.tags.tr(
                    ui.tags.th("Alerta sim"),
                    ui.tags.td(str(metrics["tp"])),
                    ui.tags.td(str(metrics["fp"])),
                ),
                ui.tags.tr(
                    ui.tags.th("Alerta não"),
                    ui.tags.td(str(metrics["fn"])),
                    ui.tags.td(str(metrics["tn"])),
                ),
            ),
            class_="sacs-table confusion-matrix",
        )


# Serve the PMTiles vector tiles (maplibre engine) from data/tiles at /geo, with HTTP Range
# support. Only data/tiles is exposed — never the duckdb/sqlite under data/.
TILES_DIR.mkdir(parents=True, exist_ok=True)
ASSETS_DIR.mkdir(parents=True, exist_ok=True)
app = App(app_ui, server, static_assets={"/geo": TILES_DIR, "/assets": ASSETS_DIR})
