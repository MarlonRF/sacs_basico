"""Choropleth feature coloring helpers for the panel map."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sacs_core.severity import SEVERITY_RANK

SEVERITY_HEX = {
    "green": "#10B981",
    "yellow": "#F59E0B",
    "orange": "#F97316",
    "red": "#DC2626",
    "extreme": "#7F1D1D",
}
NO_ALERT_HEX = "#E5E7EB"


def severity_ranks(
    alerts: Iterable[Any],
    geometries: dict[str, Any],
) -> tuple[list[str], list[int]]:
    """Map each geometry feature to a severity rank z-value.

    Returns ``(locations, z_values)`` aligned with ``geometries['features']``: the
    municipality code per feature and its latest-alert rank (0 when there is no alert).
    """
    lookup = _aggregate_to_municipality(alerts)
    locations = []
    z_values = []
    for feature in geometries.get("features", []):
        properties = feature.get("properties", {})
        code = str(properties.get("municipality_code", ""))
        locations.append(code)
        alert = lookup.get(code)
        severity = alert["severity"] if alert else None
        z_values.append(SEVERITY_RANK.get(severity, 0))
    return locations, z_values


def _aggregate_to_municipality(alerts: Iterable[Any]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for alert in _latest_alerts(alerts):
        code = str(_value(alert, "municipality_code"))
        grouped[code] = {
            "severity": str(_value(alert, "severity")),
            "expected_hospitalizations": float(_value(alert, "expected_hospitalizations") or 0.0),
            "expected_deaths": float(_value(alert, "expected_deaths") or 0.0),
            "alerts": 1,
        }
    return grouped


def _latest_alerts(alerts: Iterable[Any]) -> list[Any]:
    rows = list(alerts)
    if not rows:
        return []
    latest = max(_as_datetime(_value(alert, "valid_from")) for alert in rows)
    return [alert for alert in rows if _as_datetime(_value(alert, "valid_from")) == latest]


def _value(alert: Any, key: str) -> Any:
    if isinstance(alert, dict):
        value = alert.get(key)
    else:
        value = getattr(alert, key)
    return getattr(value, "value", value)


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))
