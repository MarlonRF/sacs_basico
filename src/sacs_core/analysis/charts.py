"""Plotly figures for precomputed exploration and DLNM artifacts."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go


def empty_figure(title: str) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(title=title, template="plotly_white", height=440)
    return fig


def _has_data(df: pd.DataFrame | None) -> bool:
    return df is not None and not df.empty


def _num(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _rgba(hex_color: str, alpha: float) -> str:
    color = hex_color.lstrip("#")
    if len(color) != 6:
        return f"rgba(107,114,128,{alpha})"
    r = int(color[0:2], 16)
    g = int(color[2:4], 16)
    b = int(color[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def _layout(fig: go.Figure, *, title: str, height: int = 420) -> go.Figure:
    fig.update_layout(
        title=title,
        template="plotly_white",
        height=height,
        margin={"r": 28, "t": 54, "l": 54, "b": 54},
        legend={"orientation": "h", "yanchor": "top", "y": -0.18, "x": 0},
    )
    return fig


def _ci_band(
    fig: go.Figure,
    x: pd.Series,
    lo: pd.Series,
    hi: pd.Series,
    color: str,
    name: str = "IC 95%",
    yaxis: str = "y",
) -> None:
    fig.add_trace(
        go.Scatter(
            x=x,
            y=lo,
            mode="lines",
            line={"width": 0},
            hoverinfo="skip",
            showlegend=False,
            name=f"{name} inferior",
            yaxis=yaxis,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=hi,
            mode="lines",
            line={"width": 0},
            fill="tonexty",
            fillcolor=_rgba(color, 0.20),
            hoverinfo="skip",
            name=name,
            yaxis=yaxis,
        )
    )


def _bounds(values: Any) -> tuple[float, float]:
    series = pd.to_numeric(pd.Series(values), errors="coerce").dropna()
    if series.empty:
        return 0.0, 1.0
    lo = float(series.min())
    hi = float(series.max())
    if lo == hi:
        pad = max(abs(lo) * 0.05, 1.0)
        return lo - pad, hi + pad
    pad = (hi - lo) * 0.04
    return lo - pad, hi + pad


def _bounds_from_columns(df: pd.DataFrame, columns: list[str]) -> tuple[float, float]:
    values = []
    for column in columns:
        if column in df:
            values.extend(df[column].tolist())
    return _bounds(values)


def _add_vertical_reference(
    fig: go.Figure,
    *,
    x: float | None,
    y_min: float,
    y_max: float,
    name: str,
    color: str,
    dash: str = "dash",
) -> None:
    if x is None:
        return
    fig.add_trace(
        go.Scatter(
            x=[x, x],
            y=[y_min, y_max],
            mode="lines",
            line={"color": color, "width": 2, "dash": dash},
            name=name,
            showlegend=True,
            hovertemplate=f"{name}: {x:.1f} °C<extra></extra>",
        )
    )
    fig.update_layout(showlegend=True)


def _ref_lines(fig: go.Figure, meta: dict[str, Any] | None, y_min: float, y_max: float) -> None:
    fig.add_hline(y=1, line_dash="dash", line_color="#6B7280")
    mmt = _num((meta or {}).get("mmt"))
    _add_vertical_reference(
        fig,
        x=mmt,
        y_min=y_min,
        y_max=y_max,
        name="MMT (menor mortalidade)",
        color="#10B981",
    )


def fig_raw_bins(raw_bins: pd.DataFrame | None, meta: dict[str, Any] | None) -> go.Figure:
    if not _has_data(raw_bins):
        return empty_figure("Dados de analise nao gerados")
    df = raw_bins.sort_values("temp_media")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["temp_media"],
            y=df["obitos_medios"],
            mode="lines+markers",
            line={"color": "#EF4444"},
            marker={"size": 7},
            name="Obitos medios",
        )
    )
    mmt = _num((meta or {}).get("mmt"))
    y_min, y_max = _bounds(df["obitos_medios"])
    _add_vertical_reference(
        fig,
        x=mmt,
        y_min=y_min,
        y_max=y_max,
        name="MMT (menor mortalidade)",
        color="#10B981",
    )
    _layout(fig, title="Exploracao bruta", height=400)
    fig.update_xaxes(title_text="temperatura media do bin (°C)")
    fig.update_yaxes(title_text="obitos medios diarios")
    return fig


def fig_rr_surface(rr_surface: pd.DataFrame | None, meta: dict[str, Any] | None) -> go.Figure:
    if not _has_data(rr_surface):
        return empty_figure("Dados de analise nao gerados")
    df = rr_surface.sort_values(["lag", "exposure"])
    pivot = df.pivot(index="lag", columns="exposure", values="rr").sort_index()
    fig = go.Figure(
        go.Contour(
            z=pivot.to_numpy(),
            x=pivot.columns.to_numpy(),
            y=pivot.index.to_numpy(),
            colorscale="Magma",
            colorbar={"title": "RR"},
            contours={"coloring": "heatmap"},
            name="RR",
            showlegend=True,
        )
    )
    mmt = _num((meta or {}).get("mmt"))
    y_min, y_max = _bounds(pivot.index.to_list())
    _add_vertical_reference(
        fig,
        x=mmt,
        y_min=y_min,
        y_max=y_max,
        name="MMT (menor mortalidade)",
        color="#10B981",
    )
    _layout(fig, title="Superficie DLNM", height=500)
    fig.update_layout(showlegend=True)
    fig.update_xaxes(title_text="temperatura media (°C)")
    fig.update_yaxes(title_text="lag (dias)")
    return fig


def fig_lag0(rr_surface: pd.DataFrame | None, meta: dict[str, Any] | None) -> go.Figure:
    if not _has_data(rr_surface):
        return empty_figure("Dados de analise nao gerados")
    df = rr_surface[pd.to_numeric(rr_surface["lag"]) == 0].sort_values("exposure")
    if df.empty:
        return empty_figure("Lag 0 nao encontrado")
    fig = go.Figure()
    _ci_band(fig, df["exposure"], df["rr_lo"], df["rr_hi"], "#EF4444")
    fig.add_trace(
        go.Scatter(
            x=df["exposure"],
            y=df["rr"],
            mode="lines",
            line={"color": "#EF4444", "width": 3},
            name="RR lag 0",
        )
    )
    y_min, y_max = _bounds_from_columns(df, ["rr_lo", "rr_hi", "rr"])
    _ref_lines(fig, meta, y_min, y_max)
    _layout(fig, title="Fatia lag 0", height=400)
    fig.update_xaxes(title_text="temperatura media (°C)")
    fig.update_yaxes(title_text="RR")
    return fig


def fig_cumulative(rr_cumulative: pd.DataFrame | None, meta: dict[str, Any] | None) -> go.Figure:
    if not _has_data(rr_cumulative):
        return empty_figure("Dados de analise nao gerados")
    df = rr_cumulative.sort_values("exposure")
    fig = go.Figure()
    _ci_band(fig, df["exposure"], df["rr_lo"], df["rr_hi"], "#A855F7")
    fig.add_trace(
        go.Scatter(
            x=df["exposure"],
            y=df["rr"],
            mode="lines",
            line={"color": "#A855F7", "width": 3},
            name="RR cumulativo",
        )
    )
    y_min, y_max = _bounds_from_columns(df, ["rr_lo", "rr_hi", "rr"])
    _ref_lines(fig, meta, y_min, y_max)
    p99 = _num((meta or {}).get("p99"))
    _add_vertical_reference(
        fig,
        x=p99,
        y_min=y_min,
        y_max=y_max,
        name="p99 calor extremo",
        color="#EF4444",
        dash="dot",
    )
    _layout(fig, title="RR cumulativo 0-21", height=400)
    fig.update_xaxes(title_text="temperatura media (°C)")
    fig.update_yaxes(title_text="RR cumulativo")
    return fig


def fig_lag_at_extreme(
    lag_at_extreme: pd.DataFrame | None, meta: dict[str, Any] | None
) -> go.Figure:
    if not _has_data(lag_at_extreme):
        return empty_figure("Dados de analise nao gerados")
    df = lag_at_extreme.sort_values("lag")
    fig = go.Figure()
    _ci_band(fig, df["lag"], df["rr_lo"], df["rr_hi"], "#F97316")
    fig.add_trace(
        go.Scatter(
            x=df["lag"],
            y=df["rr"],
            mode="lines+markers",
            line={"color": "#F97316", "width": 3},
            marker={"size": 6},
            name="RR no p99",
        )
    )
    fig.add_hline(y=1, line_dash="dash", line_color="#6B7280")
    p99 = _num((meta or {}).get("p99"))
    suffix = f" ({p99:.1f} °C)" if p99 is not None else ""
    _layout(fig, title=f"Lag-resposta no calor extremo{suffix}", height=400)
    fig.update_xaxes(title_text="lag (dias)")
    fig.update_yaxes(title_text="RR")
    return fig


def fig_validation(validation: pd.DataFrame | None, meta: dict[str, Any] | None) -> go.Figure:
    if not _has_data(validation):
        return empty_figure("Dados de analise nao gerados")
    df = validation.sort_values("exposure")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["exposure"],
            y=df["rr_fitted"],
            mode="lines",
            line={"color": "#A855F7", "width": 3},
            name="DLNM ajustado",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df["exposure"],
            y=df["rr_true"],
            mode="lines",
            line={"color": "#111827", "width": 2, "dash": "dash"},
            name="estrutura do gerador",
        )
    )
    y_min, y_max = _bounds_from_columns(df, ["rr_fitted", "rr_true"])
    _ref_lines(fig, meta, y_min, y_max)
    _layout(fig, title="Validacao ajustado vs. gerador", height=400)
    fig.update_xaxes(title_text="temperatura media (°C)")
    fig.update_yaxes(title_text="RR cumulativo")
    return fig


def fig_seasonality(explore: dict[str, Any] | None) -> go.Figure:
    seasonality = (explore or {}).get("sazonalidade") or {}
    temp = seasonality.get("temp_mensal")
    deaths = seasonality.get("obitos_mensal")
    if not temp:
        return empty_figure("Dados de exploracao nao gerados")
    months = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]
    x = months[: len(temp)]
    fig = go.Figure()
    if deaths:
        fig.add_trace(
            go.Scatter(
                x=months[: len(deaths)],
                y=deaths,
                mode="lines+markers",
                line={"color": "#EF4444", "width": 3},
                marker={"size": 7},
                name="Óbitos médios",
            )
        )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=temp,
            mode="lines+markers",
            line={"color": "#00CC6A", "width": 2},
            marker={"size": 6},
            yaxis="y2" if deaths else "y",
            name="Temperatura média",
        )
    )
    _layout(fig, title="Ciclo sazonal", height=400)
    fig.update_xaxes(title_text="mês")
    if deaths:
        fig.update_layout(
            yaxis={"title": "nº de óbitos médios diários"},
            yaxis2={
                "title": "temperatura média (°C)",
                "overlaying": "y",
                "side": "right",
                "showgrid": False,
            },
        )
    else:
        fig.update_yaxes(title_text="temperatura média (°C)")
    return fig


def fig_forecast_skill(explore: dict[str, Any] | None) -> go.Figure:
    skill = (explore or {}).get("skill")
    if not skill:
        return empty_figure("Dados de previsao nao gerados")
    df = pd.DataFrame(skill).sort_values("lead")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["lead"],
            y=df["sigma"],
            mode="lines+markers",
            line={"color": "#3B82F6", "width": 3},
            marker={"size": 7},
            name="Sigma",
        )
    )
    _layout(fig, title="Skill decay da previsao", height=360)
    fig.update_xaxes(title_text="lead (dias a frente)", dtick=1)
    fig.update_yaxes(title_text="incerteza sigma (°C)")
    return fig


def fig_forecast_temperature(explore: dict[str, Any] | None) -> go.Figure:
    forecast = (explore or {}).get("forecast_temperature") or []
    if not forecast:
        return empty_figure("Dados de previsao nao gerados")
    df = pd.DataFrame(forecast).sort_values("lead_day")
    fig = go.Figure()
    _ci_band(fig, df["lead_day"], df["temp_lo"], df["temp_hi"], "#3B82F6")
    fig.add_trace(
        go.Scatter(
            x=df["lead_day"],
            y=df["temp_mean"],
            mode="lines+markers",
            line={"color": "#3B82F6", "width": 3},
            marker={"size": 7},
            name="Temperatura média",
        )
    )
    _layout(fig, title="Previsão de temperatura", height=380)
    fig.update_xaxes(title_text="dias à frente", dtick=1)
    fig.update_yaxes(title_text="temperatura média (°C)")
    return fig


def fig_forecast_heat_excess(explore: dict[str, Any] | None) -> go.Figure:
    forecast = (explore or {}).get("forecast_heat_excess") or []
    if not forecast:
        return empty_figure("Dados de previsao nao gerados")
    df = pd.DataFrame(forecast).sort_values("lead_day")
    fig = go.Figure()
    _ci_band(fig, df["lead_day"], df["heat_index_lo"], df["heat_index_hi"], "#F97316", name="IC HI")
    fig.add_trace(
        go.Scatter(
            x=df["lead_day"],
            y=df["heat_index_mean"],
            mode="lines+markers",
            line={"color": "#F97316", "width": 3},
            marker={"size": 7},
            name="HI médio",
        )
    )
    _ci_band(
        fig,
        df["lead_day"],
        df["excess_mort_pct_lo"],
        df["excess_mort_pct_hi"],
        "#EF4444",
        name="IC excesso",
        yaxis="y2",
    )
    fig.add_trace(
        go.Scatter(
            x=df["lead_day"],
            y=df["excess_mort_pct_mean"],
            mode="lines+markers",
            line={"color": "#EF4444", "width": 3},
            marker={"size": 7},
            name="Excesso de óbitos",
            yaxis="y2",
        )
    )
    _layout(fig, title="Previsão de HI e excesso", height=380)
    fig.update_layout(
        yaxis={"title": "HI (°C)"},
        yaxis2={
            "title": "excesso de óbitos (%)",
            "overlaying": "y",
            "side": "right",
            "showgrid": False,
        },
    )
    fig.update_xaxes(title_text="dias à frente", dtick=1)
    return fig
