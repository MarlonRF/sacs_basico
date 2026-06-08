"""Pure HHWS functions ported from climasus/SACS-AMAZONIA ``R/hhws_core.R``.

Heat-Health Warning System core logic for SACS-Amazonia. Stdlib-only (no numpy),
so it is trivially testable and reusable by the synthetic generator, the
inference service, and the panel.

Two deliberate IMPROVEMENTS over the R original:

1. ``heat_index_steadman`` implements the full NWS (Rothfusz) algorithm — the
   simple-formula branch for HI < 80 F plus the low/high-RH adjustments. The R
   version used only the bare regression, which overestimates at low
   temperatures and misbehaves at low RH (relevant for the Amazonian dry season).
2. ``consecutive_exceedances`` counts the real run ending on the most recent day.
   The R alert engine used ``sum(tail(exceedance, 5))``, which counts
   non-contiguous days within the last five.

The alert taxonomy mirrors the R codes (NORMAL/ATENCAO/AVISO/EMERGENCIA/EXTREMA);
``SEVERITY_FROM_LEVEL`` maps them to the project's ``AlertSeverity`` colours.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

# --- Alert levels (R parity) ------------------------------------------------
NORMAL = "NORMAL"
ATENCAO = "ATENCAO"
AVISO = "AVISO"
EMERGENCIA = "EMERGENCIA"
EXTREMA = "EXTREMA"

ALERT_LEVELS = (NORMAL, ATENCAO, AVISO, EMERGENCIA, EXTREMA)

#: Maps the R alert level to the project's ``AlertSeverity`` enum value.
SEVERITY_FROM_LEVEL = {
    NORMAL: "green",
    ATENCAO: "yellow",
    AVISO: "orange",
    EMERGENCIA: "red",
    EXTREMA: "extreme",
}


def _finite(x: object) -> bool:
    try:
        return math.isfinite(x)  # type: ignore[arg-type]
    except TypeError:
        return False


def heat_index_steadman(tmax_c: float, rh_pct: float) -> float:
    """Heat index in degrees Celsius via the full NWS (Rothfusz) algorithm.

    Improvement over the R ``heat_index_steadman``: includes the simple-formula
    branch (HI < 80 F) and the low/high-RH corrections.
    """
    if not (-10.0 <= tmax_c <= 65.0):
        raise ValueError("tmax_c out of range [-10, 65]")
    if not (0.0 <= rh_pct <= 100.0):
        raise ValueError("rh_pct out of range [0, 100]")

    t = tmax_c * 9.0 / 5.0 + 32.0  # Celsius -> Fahrenheit
    r = rh_pct

    hi_simple = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + r * 0.094)
    if hi_simple < 80.0:
        hi_f = hi_simple
    else:
        hi_f = (
            -42.379
            + 2.04901523 * t
            + 10.14333127 * r
            - 0.22475541 * t * r
            - 0.00683783 * t * t
            - 0.05481717 * r * r
            + 0.00122874 * t * t * r
            + 0.00085282 * t * r * r
            - 0.00000199 * t * t * r * r
        )
        if r < 13.0 and 80.0 <= t <= 112.0:
            hi_f -= ((13.0 - r) / 4.0) * math.sqrt((17.0 - abs(t - 95.0)) / 17.0)
        elif r > 85.0 and 80.0 <= t <= 87.0:
            hi_f += ((r - 85.0) / 10.0) * ((87.0 - t) / 5.0)

    return (hi_f - 32.0) * 5.0 / 9.0


def quantile(values: Sequence[float], percentile: float) -> float:
    """Type-7 linear-interpolation quantile (matches R/numpy default)."""
    if not (0.0 <= percentile <= 100.0):
        raise ValueError("percentile out of range [0, 100]")
    data = sorted(v for v in values if v is not None and not _is_nan(v))
    if not data:
        raise ValueError("quantile of empty sequence")
    if len(data) == 1:
        return float(data[0])
    h = (len(data) - 1) * (percentile / 100.0)
    lo = math.floor(h)
    hi = math.ceil(h)
    return float(data[lo] + (h - lo) * (data[hi] - data[lo]))


def _is_nan(x: object) -> bool:
    return isinstance(x, float) and math.isnan(x)


def heat_threshold(ref_values: Sequence[float], percentile: float = 90.0) -> float:
    """Percentile threshold over a reference period (R ``compute_heat_threshold``)."""
    return quantile(ref_values, percentile)


def consecutive_exceedances(exceed: Sequence[bool]) -> int:
    """Length of the run of ``True`` ending on the LAST element.

    Improvement over the R alert engine, which used ``sum(tail(exceedance, 5))``.
    """
    count = 0
    for flag in reversed(list(exceed)):
        if flag:
            count += 1
        else:
            break
    return count


def detect_heat_events(
    values: Sequence[float], threshold: float, consecutive_days: int = 2
) -> list[dict]:
    """Heat events = runs of ``value > threshold`` lasting >= ``consecutive_days``.

    Mirrors the R ``rle(exceed)`` logic; returns start/end indices, duration, peak.
    """
    events: list[dict] = []
    run_start: int | None = None
    for i, v in enumerate(values):
        exceeds = v is not None and not _is_nan(v) and v > threshold
        if exceeds and run_start is None:
            run_start = i
        elif not exceeds and run_start is not None:
            _maybe_add_event(events, values, run_start, i - 1, consecutive_days)
            run_start = None
    if run_start is not None:
        _maybe_add_event(events, values, run_start, len(values) - 1, consecutive_days)
    return events


def _maybe_add_event(
    events: list[dict], values: Sequence[float], start: int, end: int, consecutive_days: int
) -> None:
    duration = end - start + 1
    if duration >= consecutive_days:
        events.append(
            {
                "start": start,
                "end": end,
                "duration": duration,
                "peak": max(values[start : end + 1]),
            }
        )


def classify_alert_level(
    heat_index: float,
    rh_pct: float,
    consecutive_days: int,
    excess_mort_pct: float,
    threshold_pct: float,
) -> str:
    """5-level HHWS classification — 1:1 port of R ``classify_alert_level``."""
    hi_extreme = _finite(heat_index) and heat_index > 52.0
    hi_high = _finite(heat_index) and heat_index > 48.0
    rh_high = _finite(rh_pct) and rh_pct > 60.0
    excess_extreme = _finite(excess_mort_pct) and excess_mort_pct > 20.0
    excess_high = _finite(excess_mort_pct) and excess_mort_pct > 10.0

    if consecutive_days >= 5 and excess_extreme and rh_high:
        return EXTREMA
    if consecutive_days >= 3 and excess_high:
        return EMERGENCIA
    if consecutive_days >= 2 or hi_extreme:
        return AVISO
    if (threshold_pct > 0 and consecutive_days >= 1) or hi_high:
        return ATENCAO
    return NORMAL


def evaluate_hhws(
    predicted_alert: Sequence[bool], observed_event: Sequence[bool]
) -> dict:
    """Contingency-table skill metrics — 1:1 port of R ``evaluate_hhws``.

    Sensitivity, specificity, PPV, NPV and PSS (Peirce Skill Score).
    """
    if len(predicted_alert) != len(observed_event):
        raise ValueError("predicted and observed must have the same length")
    tp = fp = tn = fn = 0
    for p, o in zip(predicted_alert, observed_event, strict=True):
        if p and o:
            tp += 1
        elif p and not o:
            fp += 1
        elif (not p) and o:
            fn += 1
        else:
            tn += 1
    sensitivity = tp / (tp + fn) if (tp + fn) else float("nan")
    specificity = tn / (tn + fp) if (tn + fp) else float("nan")
    ppv = tp / (tp + fp) if (tp + fp) else float("nan")
    npv = tn / (tn + fn) if (tn + fn) else float("nan")
    pss = sensitivity - (1.0 - specificity)
    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "sensitivity": sensitivity,
        "specificity": specificity,
        "ppv": ppv,
        "npv": npv,
        "pss": pss,
    }


def _doy(d: date) -> int:
    return d.timetuple().tm_yday


def estimate_excess_mortality(
    dates: Sequence[date],
    deaths: Sequence[float],
    n_baseline_years: int = 5,
    method: str = "direct",
    doy_window: int = 15,
) -> list[dict]:
    """Daily excess mortality vs a rolling day-of-year baseline.

    Port of R ``estimate_excess_mortality``. Baseline for day ``t`` = mean deaths
    over ``doy +/- doy_window`` across the ``n_baseline_years`` calendar years
    before ``t``. The confidence interval uses a normal (Poisson) approximation;
    the R version used exact ``qpois`` — switch when scipy becomes a dependency.
    """
    by_year_doy: dict[tuple[int, int], float] = {
        (d.year, _doy(d)): float(n) for d, n in zip(dates, deaths, strict=False)
    }
    results: list[dict] = []
    for d, n in zip(dates, deaths, strict=False):
        year, doy = d.year, _doy(d)
        window = {((doy - 1 + off) % 365) + 1 for off in range(-doy_window, doy_window + 1)}
        baseline = [
            by_year_doy[(by, wd)]
            for by in range(year - n_baseline_years, year)
            for wd in window
            if (by, wd) in by_year_doy
        ]
        expected = sum(baseline) / len(baseline) if baseline else float("nan")
        obs = float(n)
        if method == "ratio":
            excess = obs / expected if expected else float("nan")
        else:
            excess = obs - expected
        excess_pct = (
            (obs - expected) / expected * 100.0 if (_finite(expected) and expected > 0) else float("nan")
        )
        if _finite(expected) and expected > 0:
            se = math.sqrt(expected)
            ci_lower = max(0.0, expected - 1.96 * se)
            ci_upper = expected + 1.96 * se
        else:
            ci_lower = ci_upper = float("nan")
        results.append(
            {
                "date": d,
                "observed": obs,
                "expected": expected,
                "excess": excess,
                "excess_pct": excess_pct,
                "ci_lower": ci_lower,
                "ci_upper": ci_upper,
            }
        )
    return results
