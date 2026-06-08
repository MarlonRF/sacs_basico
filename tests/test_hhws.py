"""Tests for the ported HHWS core (mirrors R tests/testthat/test-hhws_core.R)."""

from datetime import date, timedelta

import pytest

from sacs_core.hhws import (
    ATENCAO,
    AVISO,
    EMERGENCIA,
    EXTREMA,
    NORMAL,
    classify_alert_level,
    consecutive_exceedances,
    detect_heat_events,
    estimate_excess_mortality,
    evaluate_hhws,
    heat_index_steadman,
    quantile,
)


def test_heat_index_matches_nws_chart():
    # 32.2 C (90 F) / 70% RH -> ~40.6 C (105 F) per the NWS heat-index chart.
    assert heat_index_steadman(32.2, 70) == pytest.approx(40.6, abs=1.5)


def test_heat_index_increases_with_humidity():
    assert heat_index_steadman(35, 80) > heat_index_steadman(35, 30)


def test_heat_index_validates_ranges():
    with pytest.raises(ValueError):
        heat_index_steadman(100, 50)
    with pytest.raises(ValueError):
        heat_index_steadman(30, 150)


def test_quantile_type7():
    assert quantile(list(range(1, 101)), 90) == pytest.approx(90.1)


def test_consecutive_exceedances_counts_run_ending_today():
    assert consecutive_exceedances([False, True, True, False, True, True, True]) == 3
    assert consecutive_exceedances([True, True, True]) == 3
    assert consecutive_exceedances([True, True, False]) == 0
    assert consecutive_exceedances([]) == 0


def test_detect_heat_events():
    values = [10, 40, 41, 42, 10, 43, 44, 10]
    events = detect_heat_events(values, threshold=35, consecutive_days=2)
    assert len(events) == 2
    assert events[0] == {"start": 1, "end": 3, "duration": 3, "peak": 42}


@pytest.mark.parametrize(
    "hi, rh, consec, excess, thr, expected",
    [
        (40, 50, 0, 0, 0, NORMAL),
        (49, 50, 0, 0, 0, ATENCAO),       # hi_high (> 48)
        (40, 50, 1, 0, 90, ATENCAO),      # threshold active + 1 day
        (40, 50, 2, 0, 0, AVISO),         # 2 consecutive days
        (53, 50, 0, 0, 0, AVISO),         # hi_extreme (> 52)
        (40, 50, 3, 12, 0, EMERGENCIA),   # 3 days + excess > 10
        (40, 65, 5, 25, 0, EXTREMA),      # 5 days + excess > 20 + rh > 60
    ],
)
def test_classify_alert_level(hi, rh, consec, excess, thr, expected):
    assert classify_alert_level(hi, rh, consec, excess, thr) == expected


def test_evaluate_hhws_metrics():
    res = evaluate_hhws([True, True, False, False], [True, False, True, False])
    assert (res["tp"], res["fp"], res["fn"], res["tn"]) == (1, 1, 1, 1)
    assert res["sensitivity"] == pytest.approx(0.5)
    assert res["specificity"] == pytest.approx(0.5)
    assert res["pss"] == pytest.approx(0.0)


def test_excess_mortality_detects_spike():
    dates: list[date] = []
    deaths: list[float] = []
    start = date(2020, 1, 1)
    for day in range(3 * 365):
        dates.append(start + timedelta(days=day))
        deaths.append(10.0)
    spike_idx = 2 * 365 + 180  # mid-year of the 3rd year -> full baseline window
    deaths[spike_idx] = 20.0
    res = estimate_excess_mortality(dates, deaths, n_baseline_years=2)
    row = res[spike_idx]
    assert row["expected"] == pytest.approx(10.0, abs=0.5)
    assert row["excess_pct"] == pytest.approx(100.0, abs=10)


# ─── heat_index_steadman — fronteiras e correções NWS ────────────────────────

@pytest.mark.parametrize("tmax_c, rh_pct", [
    (-10.0, 50.0),   # limite inferior exato (deve passar)
    (65.0, 50.0),    # limite superior exato (deve passar)
    (0.0, 0.0),      # RH zero (estação seca extrema)
    (0.0, 100.0),    # RH máximo
])
def test_heat_index_boundary_values_are_valid(tmax_c, rh_pct):
    import math
    result = heat_index_steadman(tmax_c, rh_pct)
    assert isinstance(result, float)
    assert math.isfinite(result)


@pytest.mark.parametrize("tmax_c, rh_pct", [
    (-10.001, 50.0),
    (65.001, 50.0),
    (30.0, -0.001),
    (30.0, 100.001),
])
def test_heat_index_out_of_range_raises(tmax_c, rh_pct):
    with pytest.raises(ValueError):
        heat_index_steadman(tmax_c, rh_pct)


def test_heat_index_low_rh_correction_reduces_hi():
    """r < 13 e 80 <= t(F) <= 112: correção NWS subtrai valor positivo.
    Seca amazônica: temperatura alta, umidade muito baixa."""
    # 32°C = 89.6°F; RH=5% → baixa umidade, zona de ajuste ativada
    hi_low_rh = heat_index_steadman(32.0, 5.0)
    hi_at_threshold = heat_index_steadman(32.0, 13.0)  # limiar — sem ajuste
    assert hi_low_rh < hi_at_threshold


def test_heat_index_high_rh_correction_increases_hi():
    """r > 85 e 80 <= t(F) <= 87: correção NWS adiciona valor positivo."""
    # 29.5°C ≈ 85.1°F; RH=90% → alta umidade, zona de ajuste ativada
    hi_high_rh = heat_index_steadman(29.5, 90.0)
    hi_at_threshold = heat_index_steadman(29.5, 85.0)  # limiar — sem ajuste
    assert hi_high_rh > hi_at_threshold


# ─── consecutive_exceedances — casos limite ───────────────────────────────────

def test_consecutive_exceedances_single_true():
    assert consecutive_exceedances([True]) == 1


def test_consecutive_exceedances_single_false():
    assert consecutive_exceedances([False]) == 0


def test_consecutive_exceedances_alternating_ends_false():
    assert consecutive_exceedances([True, False, True, False]) == 0


def test_consecutive_exceedances_alternating_ends_true():
    assert consecutive_exceedances([False, True, False, True]) == 1


# ─── quantile — casos degenerados ────────────────────────────────────────────

def test_quantile_extremes():
    data = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert quantile(data, 0.0) == pytest.approx(10.0)
    assert quantile(data, 100.0) == pytest.approx(50.0)
    assert quantile(data, 50.0) == pytest.approx(30.0)


def test_quantile_single_element():
    assert quantile([42.0], 0.0) == pytest.approx(42.0)
    assert quantile([42.0], 50.0) == pytest.approx(42.0)
    assert quantile([42.0], 100.0) == pytest.approx(42.0)


def test_quantile_ignores_none_and_nan():
    data = [10.0, None, float("nan"), 30.0]
    assert quantile(data, 50.0) == pytest.approx(20.0)


def test_quantile_empty_raises():
    with pytest.raises(ValueError, match="empty"):
        quantile([], 50.0)


def test_quantile_invalid_percentile_raises():
    with pytest.raises(ValueError, match="percentile"):
        quantile([1.0, 2.0], -1.0)
    with pytest.raises(ValueError, match="percentile"):
        quantile([1.0, 2.0], 100.001)


# ─── evaluate_hhws — casos degenerados ───────────────────────────────────────

def test_evaluate_hhws_no_events_observed():
    """Sem eventos reais: sensitivity é NaN, pss é NaN."""
    import math
    res = evaluate_hhws([True, False, True], [False, False, False])
    assert res["tp"] == 0
    assert res["fn"] == 0
    assert math.isnan(res["sensitivity"])


def test_evaluate_hhws_all_predicted_true():
    res = evaluate_hhws([True, True, True, True], [True, False, True, False])
    assert res["tp"] == 2
    assert res["fp"] == 2
    assert res["fn"] == 0
    assert res["tn"] == 0


def test_evaluate_hhws_all_predicted_false():
    res = evaluate_hhws([False, False, False, False], [True, False, True, False])
    assert res["tp"] == 0
    assert res["fp"] == 0
    assert res["fn"] == 2
    assert res["tn"] == 2


def test_evaluate_hhws_perfect_prediction():
    res = evaluate_hhws([True, False, True, False], [True, False, True, False])
    assert res["sensitivity"] == pytest.approx(1.0)
    assert res["specificity"] == pytest.approx(1.0)
    assert res["pss"] == pytest.approx(1.0)
