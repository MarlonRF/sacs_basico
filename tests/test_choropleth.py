"""Tests for sacs_core.geo.choropleth helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sacs_core.geo.choropleth import (
    _latest_alerts,
    severity_ranks,
)

# ─── helpers ─────────────────────────────────────────────────────────────────

T0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)


class _FakeAlert:
    def __init__(self, code: str, severity: str, valid_from: datetime, uf: str = "AM"):
        self.municipality_code = code
        self.severity = severity
        self.valid_from = valid_from
        self.expected_hospitalizations = 1.0
        self.expected_deaths = 0.05
        self.uf = uf


def _geo(code: str) -> dict:
    return {"type": "Feature", "properties": {"municipality_code": code, "uf": "AM"}}


# ─── _latest_alerts ──────────────────────────────────────────────────────────

def test_latest_alerts_empty_returns_empty():
    assert _latest_alerts([]) == []


def test_latest_alerts_single_element_returns_it():
    a = _FakeAlert("1100205", "red", T0)
    result = _latest_alerts([a])
    assert result == [a]


def test_latest_alerts_two_timestamps_returns_newer():
    old = _FakeAlert("1100205", "green", T0)
    new = _FakeAlert("1300300", "red", T1)
    result = _latest_alerts([old, new])
    assert len(result) == 1
    assert result[0] is new


def test_latest_alerts_same_timestamp_returns_all():
    """Dois alertas com timestamp idêntico: ambos devem ser retornados."""
    a1 = _FakeAlert("1100205", "green", T0)
    a2 = _FakeAlert("1300300", "red", T0)
    result = _latest_alerts([a1, a2])
    assert len(result) == 2


def test_latest_alerts_all_same_timestamp_returns_all():
    alerts = [_FakeAlert(f"110020{i}", "yellow", T0) for i in range(5)]
    assert len(_latest_alerts(alerts)) == 5


def test_latest_alerts_only_newest_day_selected():
    """De 3 dias distintos, apenas os alertas do mais recente são retornados."""
    d0 = _FakeAlert("A", "green", T0)
    d1 = _FakeAlert("B", "yellow", T0 + timedelta(days=1))
    d2 = _FakeAlert("C", "red", T0 + timedelta(days=2))
    result = _latest_alerts([d0, d1, d2])
    assert len(result) == 1
    assert result[0] is d2


# ─── severity_ranks ──────────────────────────────────────────────────────────

def test_severity_ranks_no_alerts_returns_zeros():
    geometries = {"features": [_geo("1100205"), _geo("1300300")]}
    locations, z_values = severity_ranks([], geometries)
    assert locations == ["1100205", "1300300"]
    assert z_values == [0, 0]


def test_severity_ranks_single_alert_matches_code():
    geometries = {"features": [_geo("1100205"), _geo("1300300")]}
    alerts = [_FakeAlert("1100205", "red", T0)]
    locations, z_values = severity_ranks(alerts, geometries)
    idx = locations.index("1100205")
    assert z_values[idx] == 4  # SEVERITY_RANK["red"]
    idx2 = locations.index("1300300")
    assert z_values[idx2] == 0  # sem alerta


def test_severity_ranks_empty_geometries():
    locations, z_values = severity_ranks([], {"features": []})
    assert locations == []
    assert z_values == []
