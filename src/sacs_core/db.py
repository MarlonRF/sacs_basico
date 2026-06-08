"""SQLite persistence for the synthetic MVP."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path

from sacs_core.config import Settings, get_settings
from sacs_core.schemas import AlertRecord

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    municipality_code TEXT NOT NULL,
    municipality_name TEXT NOT NULL,
    uf TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL,
    temperature_c REAL NOT NULL,
    heat_index_c REAL NOT NULL,
    excess_mort_pct REAL NOT NULL DEFAULT 0.0,
    expected_hospitalizations REAL NOT NULL,
    expected_deaths REAL NOT NULL,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alerts_created_at ON alerts(created_at);
CREATE INDEX IF NOT EXISTS idx_alerts_municipality ON alerts(municipality_code);
CREATE INDEX IF NOT EXISTS idx_alerts_municipality_valid_from
    ON alerts(municipality_code, valid_from);
"""


def connect(settings: Settings | None = None) -> sqlite3.Connection:
    settings = settings or get_settings()
    path = settings.sqlite_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


_initialized_paths: set[Path] = set()


def _do_init(settings: Settings) -> None:
    with connect(settings) as conn:
        conn.executescript(SCHEMA_SQL)
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(alerts)").fetchall()
        }
        if "excess_mort_pct" not in columns:
            conn.execute("ALTER TABLE alerts ADD COLUMN excess_mort_pct REAL NOT NULL DEFAULT 0.0")


def _ensure_initialized(settings: Settings) -> None:
    if settings.sqlite_path not in _initialized_paths:
        _do_init(settings)
        _initialized_paths.add(settings.sqlite_path)


def init_database(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    _ensure_initialized(settings)
    return settings.sqlite_path


def upsert_alerts(alerts: Iterable[AlertRecord], settings: Settings | None = None) -> int:
    settings = settings or get_settings()
    _ensure_initialized(settings)
    rows = []
    for alert in alerts:
        data = alert.model_dump(mode="json")
        rows.append(
            (
                data["alert_id"],
                data["municipality_code"],
                data["municipality_name"],
                data["uf"],
                data["valid_from"],
                data["valid_to"],
                data["severity"],
                data["status"],
                data["temperature_c"],
                data["heat_index_c"],
                data["excess_mort_pct"],
                data["expected_hospitalizations"],
                data["expected_deaths"],
                data["model_name"],
                data["model_version"],
                data["created_at"],
            )
        )

    with connect(settings) as conn:
        conn.executemany(
            """
            INSERT INTO alerts (
                alert_id, municipality_code, municipality_name, uf, valid_from, valid_to,
                severity, status, temperature_c, heat_index_c, excess_mort_pct,
                expected_hospitalizations, expected_deaths, model_name, model_version, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(alert_id) DO UPDATE SET
                municipality_code=excluded.municipality_code,
                municipality_name=excluded.municipality_name,
                uf=excluded.uf,
                valid_from=excluded.valid_from,
                valid_to=excluded.valid_to,
                severity=excluded.severity,
                status=excluded.status,
                temperature_c=excluded.temperature_c,
                heat_index_c=excluded.heat_index_c,
                excess_mort_pct=excluded.excess_mort_pct,
                expected_hospitalizations=excluded.expected_hospitalizations,
                expected_deaths=excluded.expected_deaths,
                model_name=excluded.model_name,
                model_version=excluded.model_version,
                created_at=excluded.created_at
            """,
            rows,
        )
    return len(rows)


def list_alerts(limit: int = 100, settings: Settings | None = None) -> list[AlertRecord]:
    settings = settings or get_settings()
    _ensure_initialized(settings)
    with connect(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM alerts ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_row_to_alert(row) for row in rows]


def list_alerts_for_municipality(
    municipality_code: str,
    limit: int = 2_000,
    settings: Settings | None = None,
) -> list[AlertRecord]:
    settings = settings or get_settings()
    _ensure_initialized(settings)
    code = str(municipality_code).zfill(7)
    with connect(settings) as conn:
        rows = conn.execute(
            """
            SELECT * FROM alerts
            WHERE municipality_code = ?
            ORDER BY valid_from ASC
            LIMIT ?
            """,
            (code, limit),
        ).fetchall()
    return [_row_to_alert(row) for row in rows]


def latest_alert(settings: Settings | None = None) -> AlertRecord | None:
    settings = settings or get_settings()
    _ensure_initialized(settings)
    with connect(settings) as conn:
        row = conn.execute("SELECT * FROM alerts ORDER BY created_at DESC LIMIT 1").fetchone()
    return _row_to_alert(row) if row else None


def _row_to_alert(row: sqlite3.Row) -> AlertRecord:
    return AlertRecord.model_validate(dict(row))
