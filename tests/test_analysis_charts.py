from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from sacs_core.analysis import charts


def _meta() -> dict:
    return {"mmt": 29.5, "p99": 35.0}


def _rr_surface() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "exposure": [28.0, 29.0, 28.0, 29.0],
            "lag": [0, 0, 1, 1],
            "rr": [1.0, 1.1, 1.0, 1.05],
            "rr_lo": [0.9, 1.0, 0.9, 0.95],
            "rr_hi": [1.1, 1.2, 1.1, 1.15],
        }
    )


def test_dlnm_chart_builders_return_figures_with_expected_traces():
    raw_bins = pd.DataFrame({"temp_media": [28.0, 29.0], "obitos_medios": [10.0, 11.0]})
    cumulative = pd.DataFrame(
        {"exposure": [28.0, 29.0], "rr": [1.0, 1.1], "rr_lo": [0.9, 1.0], "rr_hi": [1.1, 1.2]}
    )
    lag_extreme = pd.DataFrame(
        {"lag": [0, 1], "rr": [1.2, 1.1], "rr_lo": [1.0, 0.95], "rr_hi": [1.4, 1.25]}
    )
    validation = pd.DataFrame(
        {"exposure": [28.0, 29.0], "rr_fitted": [1.0, 1.1], "rr_true": [1.0, 1.05]}
    )

    assert isinstance(charts.fig_raw_bins(raw_bins, _meta()), go.Figure)
    assert len(charts.fig_raw_bins(raw_bins, _meta()).data) == 2
    assert len(charts.fig_rr_surface(_rr_surface(), _meta()).data) == 2
    assert len(charts.fig_lag0(_rr_surface(), _meta()).data) == 4
    assert len(charts.fig_cumulative(cumulative, _meta()).data) == 5
    assert len(charts.fig_lag_at_extreme(lag_extreme, _meta()).data) == 3
    assert len(charts.fig_validation(validation, _meta()).data) == 3


def test_explore_chart_builders_return_figures():
    explore = {
        "sazonalidade": {
            "temp_mensal": [28.0, 29.0, 30.0],
            "obitos_mensal": [10.0, 11.0, 12.0],
        },
        "forecast_temperature": [
            {"lead_day": 1, "temp_mean": 29.0, "temp_lo": 28.0, "temp_hi": 30.0},
            {"lead_day": 2, "temp_mean": 30.0, "temp_lo": 28.5, "temp_hi": 31.5},
        ],
        "forecast_heat_excess": [
            {
                "lead_day": 1,
                "heat_index_mean": 41.0,
                "heat_index_lo": 39.0,
                "heat_index_hi": 43.0,
                "excess_mort_pct_mean": 6.6,
                "excess_mort_pct_lo": 4.0,
                "excess_mort_pct_hi": 8.0,
            },
            {
                "lead_day": 2,
                "heat_index_mean": 40.0,
                "heat_index_lo": 38.0,
                "heat_index_hi": 42.0,
                "excess_mort_pct_mean": 4.1,
                "excess_mort_pct_lo": 2.0,
                "excess_mort_pct_hi": 6.0,
            },
        ],
    }

    seasonality = charts.fig_seasonality(explore)
    forecast_temperature = charts.fig_forecast_temperature(explore)
    forecast_heat_excess = charts.fig_forecast_heat_excess(explore)

    assert isinstance(seasonality, go.Figure)
    assert len(seasonality.data) == 2
    assert seasonality.layout.yaxis.title.text == "nº de óbitos médios diários"
    assert seasonality.layout.yaxis2.title.text == "temperatura média (°C)"
    assert isinstance(forecast_temperature, go.Figure)
    assert len(forecast_temperature.data) == 3
    assert isinstance(forecast_heat_excess, go.Figure)
    assert len(forecast_heat_excess.data) == 6


def test_chart_builders_return_empty_figure_without_data():
    fig = charts.fig_raw_bins(None, _meta())

    assert isinstance(fig, go.Figure)
    assert len(fig.data) == 0
