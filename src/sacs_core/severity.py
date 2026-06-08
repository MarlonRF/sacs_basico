"""Single source of truth for alert severity ordering and labels."""

from __future__ import annotations

SEVERITY_ORDER: dict[str, int] = {
    "green": 0,
    "yellow": 1,
    "orange": 2,
    "red": 3,
    "extreme": 4,
}

SEVERITY_RANK: dict[str, int] = {
    "green": 1,
    "yellow": 2,
    "orange": 3,
    "red": 4,
    "extreme": 5,
}

SEVERITY_LABELS: dict[str, str] = {
    "green": "Normal",
    "yellow": "Atencao",
    "orange": "Aviso",
    "red": "Emergencia",
    "extreme": "Extrema",
}
