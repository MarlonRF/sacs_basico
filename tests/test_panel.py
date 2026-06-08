from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest


def test_panel_app_imports():
    pytest.importorskip("shiny")

    from apps.panel.app import app

    assert app is not None


def test_panel_app_imports_without_analysis_artifacts(tmp_path):
    env = os.environ.copy()
    env["SACS_ANALYSIS_DIR"] = str(tmp_path / "missing")
    result = subprocess.run(
        [sys.executable, "-c", "from apps.panel.app import app; print(app is not None)"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "True" in result.stdout


def test_panel_navbar_labels_values_and_analysis_outputs():
    from apps.panel.app import app_ui

    html = str(app_ui)
    assert "Home" in html
    assert "Explorar dados" in html
    assert "An\u00e1lise" in html
    assert "Sobre" in html
    assert "Sistema de Alerta de Clima e Sa\u00fade (SACS) - Amaz\u00f4nia" in html
    assert "MAPA" in html
    assert "TABELA - munic\u00edpios" in html
    assert "DLNM" in html
    assert "HHWS" in html
    for value in ["home", "explorar", "analise", "sobre", "mapa", "tabela", "dlnm", "hhws"]:
        assert f'data-value="{value}"' in html
    assert 'data-value="municipios"' not in html
    for output_id in [
        "dlnm_raw_bins",
        "dlnm_surface",
        "dlnm_lag0",
        "dlnm_cumulative",
        "dlnm_lag_extreme",
        "dlnm_validation",
        "evaluation_metrics",
        "confusion_matrix",
        "home_top_municipalities",
        "home_alerts_table",
        "home_table_muni",
        "explore_forecast_temperature",
        "explore_forecast_heat_excess",
        "analysis_context_dlnm",
        "analysis_context_hhws",
    ]:
        assert output_id in html
    assert "panel-strip" not in html


def test_about_page_and_footer_static_texts():
    from apps.panel.app import app_ui

    html = str(app_ui)
    assert "O Painel SACS-Amaz\u00f4nia \u00e9 parte do projeto ClimaSUS." in html
    assert "Participam e apoiam este projeto" in html
    assert "Dr. Max Anjos" in html
    assert "Marlon Resende Faria" in html
    assert "Andrey Ara\u00fajo" in html
    assert "Este painel \u00e9 parte do projeto" in html
    assert "https://climasus.github.io/" in html
    assert "assets/logos/assets/logo_ccsro_fiocruz.png" in html
    assert "assets/logos/assets/logo_inct_conexao.jpg" in html
    assert "Outros apoiadores" not in html


def test_hhws_explanation_static_texts():
    from apps.panel.app import app_ui

    html = str(app_ui)
    assert "Sensibilidade = TP / (TP + FN)" in html
    assert "Especificidade = TN / (TN + FP)" in html
    assert "PPV = TP / (TP + FP)" in html
    assert "PSS = Sensibilidade + Especificidade - 1" in html
    assert "matriz de confus\u00e3o" in html


def test_initial_filters_prefer_porto_velho_when_available():
    from apps.panel.app import DEFAULT_MUNICIPALITY_CODE, DEFAULT_UF, _initial_filter_choices

    ufs, choices, selected_uf, selected_muni = _initial_filter_choices()
    if DEFAULT_UF in ufs:
        assert selected_uf == DEFAULT_UF
    if DEFAULT_MUNICIPALITY_CODE in choices:
        assert selected_muni == DEFAULT_MUNICIPALITY_CODE


def test_home_alerts_table_view_contains_alert_and_days_columns():
    from apps.panel.app import _home_alerts_table_view

    html = str(
        _home_alerts_table_view(
            pd.DataFrame(
                [
                    {
                        "Codigo": "1100205",
                        "Municipio": "Porto Velho",
                        "UF": "RO",
                        "Alerta": "Aviso",
                        "severity_hex": "#EF6C00",
                        "HI (°C)": 41.0,
                        "Excesso (%)": 6.6,
                        "Dias": "02/06/2026",
                    }
                ]
            )
        )
    )
    assert "Alerta" in html
    assert "Dias" in html
    assert "Aviso" in html


# ─── _highest_severity ───────────────────────────────────────────────────────

def test_highest_severity_empty_series():
    from apps.panel.app import _highest_severity

    assert _highest_severity(pd.Series([], dtype=str)) == "-"


def test_highest_severity_single_value():
    from apps.panel.app import _highest_severity

    assert _highest_severity(pd.Series(["green"])) == "green"


def test_highest_severity_returns_maximum():
    from apps.panel.app import _highest_severity

    s = pd.Series(["green", "orange", "yellow", "red"])
    assert _highest_severity(s) == "red"


def test_highest_severity_all_extreme():
    from apps.panel.app import _highest_severity

    assert _highest_severity(pd.Series(["extreme", "extreme"])) == "extreme"


def test_highest_severity_invalid_values_only_returns_dash():
    """Série só com valores inválidos não lança KeyError."""
    from apps.panel.app import _highest_severity

    assert _highest_severity(pd.Series(["unknown", "", "none"])) == "-"


def test_highest_severity_mixed_valid_and_invalid():
    """Valores inválidos são ignorados; o máximo é calculado sobre os válidos."""
    from apps.panel.app import _highest_severity

    result = _highest_severity(pd.Series(["green", "invalid_level", "red"]))
    assert result == "red"


# ─── _alerts_frame ───────────────────────────────────────────────────────────

def test_alerts_frame_empty_input():
    from apps.panel.app import ALERT_COLUMNS, _alerts_frame

    df = _alerts_frame([])
    assert df.empty
    for col in ALERT_COLUMNS:
        assert col in df.columns


def test_alerts_frame_adds_derived_columns():
    from apps.panel.app import _alerts_frame
    from sacs_core.synthetic import generate_alerts

    df = _alerts_frame(generate_alerts(seed=42, days=2, municipalities=2))
    assert "date" in df.columns
    assert "severity_rank" in df.columns
    assert df["severity_rank"].notna().all()


@pytest.fixture
def sample_df():
    from apps.panel.app import _alerts_frame
    from sacs_core.synthetic import generate_alerts

    return _alerts_frame(generate_alerts(seed=42, days=5, municipalities=3))


# ─── _snapshot_date (forecast horizon 1-7d) ──────────────────────────────────

def test_snapshot_date_empty_returns_none():
    from apps.panel.app import _alerts_frame, _snapshot_date

    assert _snapshot_date(_alerts_frame([]), 1) is None


def test_snapshot_date_horizon_advances(sample_df):
    from apps.panel.app import _snapshot_date

    assert _snapshot_date(sample_df, 1) < _snapshot_date(sample_df, 3)


def test_snapshot_date_clamps_to_last_available(sample_df):
    from apps.panel.app import _snapshot_date

    dates = sorted(sample_df["date"].unique())
    assert _snapshot_date(sample_df, 999) == dates[-1]


# ─── _municipality_summary (one row per municipality, for the table) ──────────

def test_municipality_summary_one_row_per_muni(sample_df):
    from apps.panel.app import _municipality_summary

    summary = _municipality_summary(sample_df)
    assert len(summary) == sample_df["municipality_code"].nunique()
    assert "Codigo" in summary.columns


def test_municipality_summary_empty():
    from apps.panel.app import _alerts_frame, _municipality_summary

    assert _municipality_summary(_alerts_frame([])).empty


# ─── _municipality_series (time series of the selected municipality) ──────────

def test_municipality_series_without_selection_returns_figure(sample_df):
    from apps.panel.app import _municipality_series

    assert _municipality_series(sample_df, None) is not None


def test_municipality_series_for_selected_code(sample_df):
    from apps.panel.app import _municipality_series

    code = sample_df["municipality_code"].iloc[0]
    fig = _municipality_series(sample_df, code)
    assert len(fig.data) == 2  # heat index + excess mortality


def test_municipality_series_view_without_selection_returns_placeholder():
    from apps.panel.app import _municipality_series_view

    html = str(_municipality_series_view([], None))
    assert "series-placeholder" in html


def test_municipality_series_view_for_selected_code_returns_svg():
    from apps.panel.app import _municipality_series_view
    from sacs_core.synthetic import generate_alerts

    records = generate_alerts(seed=42, days=3, municipalities=1)
    html = str(_municipality_series_view(records, records[0].municipality_code))
    assert "series-svg" in html
    assert "polyline" in html


# ─── _alert_color_payload (maplibre engine: {cod_ibge: hex}) ──────────────────

def test_alert_color_payload_keys_and_hex():
    from apps.panel.app import _alert_color_payload
    from sacs_core import geo
    from sacs_core.synthetic import generate_alerts

    records = generate_alerts(seed=42, days=2, municipalities=3)
    payload = _alert_color_payload(records)
    assert set(payload) == {str(r.municipality_code) for r in records}
    valid = set(geo.SEVERITY_HEX.values()) | {geo.NO_ALERT_HEX}
    assert all(isinstance(k, str) for k in payload)
    assert all(v in valid for v in payload.values())


def test_alert_color_payload_empty():
    from apps.panel.app import _alert_color_payload

    assert _alert_color_payload([]) == {}
