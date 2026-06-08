"""Integration tests for sacs_core.db (SQLite persistence)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sacs_core.config import Settings
from sacs_core.db import (
    _initialized_paths,
    init_database,
    latest_alert,
    list_alerts,
    list_alerts_for_municipality,
    upsert_alerts,
)
from sacs_core.schemas import AlertRecord, AlertSeverity, AlertStatus


def _make_settings(tmp_path) -> Settings:
    return Settings(database_url=f"sqlite:///{tmp_path / 'test.sqlite'}")


def _make_alert(
    alert_id: str = "1100205-2026-06-01",
    severity: str = "green",
    created_offset_s: int = 0,
) -> AlertRecord:
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    return AlertRecord(
        alert_id=alert_id,
        municipality_code="1100205",
        municipality_name="Porto Velho",
        uf="RO",
        valid_from=now + timedelta(seconds=created_offset_s),
        valid_to=now + timedelta(days=1, seconds=created_offset_s),
        severity=AlertSeverity(severity),
        status=AlertStatus.published,
        temperature_c=35.0,
        heat_index_c=40.0,
        expected_hospitalizations=5.0,
        expected_deaths=0.1,
        model_name="test",
        model_version="0.1.0",
        created_at=now + timedelta(seconds=created_offset_s),
    )


# -- banco vazio ---------------------------------------------------------------

def test_latest_alert_empty_db_returns_none(tmp_path):
    s = _make_settings(tmp_path)
    assert latest_alert(s) is None


def test_list_alerts_empty_db_returns_empty_list(tmp_path):
    s = _make_settings(tmp_path)
    assert list_alerts(settings=s) == []


# -- round-trip básico ----------------------------------------------------------

def test_upsert_and_list_round_trip(tmp_path):
    s = _make_settings(tmp_path)
    count = upsert_alerts([_make_alert()], settings=s)
    assert count == 1
    results = list_alerts(settings=s)
    assert len(results) == 1
    r = results[0]
    assert r.municipality_code == "1100205"
    assert r.severity == AlertSeverity.green
    assert r.model_name == "test"


def test_upsert_multiple_returns_correct_count(tmp_path):
    s = _make_settings(tmp_path)
    alerts = [_make_alert(alert_id=f"ID-{i}", created_offset_s=i) for i in range(5)]
    assert upsert_alerts(alerts, settings=s) == 5
    assert len(list_alerts(settings=s)) == 5


# -- semântica de upsert -------------------------------------------------------

def test_upsert_same_id_updates_existing(tmp_path):
    s = _make_settings(tmp_path)
    upsert_alerts([_make_alert(severity="green")], settings=s)
    upsert_alerts([_make_alert(severity="red")], settings=s)  # mesmo alert_id
    results = list_alerts(settings=s)
    assert len(results) == 1
    assert results[0].severity == AlertSeverity.red


# -- latest_alert --------------------------------------------------------------

def test_latest_alert_returns_most_recent(tmp_path):
    s = _make_settings(tmp_path)
    upsert_alerts([
        _make_alert(alert_id="A", created_offset_s=0),
        _make_alert(alert_id="B", created_offset_s=60),
    ], settings=s)
    result = latest_alert(s)
    assert result is not None
    assert result.alert_id == "B"


# -- limit ---------------------------------------------------------------------

def test_list_alerts_respects_limit(tmp_path):
    s = _make_settings(tmp_path)
    alerts = [_make_alert(alert_id=f"ID-{i}", created_offset_s=i) for i in range(10)]
    upsert_alerts(alerts, settings=s)
    assert len(list_alerts(limit=3, settings=s)) == 3


def test_list_alerts_for_municipality_filters_and_sorts(tmp_path):
    s = _make_settings(tmp_path)
    other = _make_alert(alert_id="OTHER", created_offset_s=30)
    other.municipality_code = "1302603"
    alerts = [
        _make_alert(alert_id="B", created_offset_s=60),
        other,
        _make_alert(alert_id="A", created_offset_s=0),
    ]
    upsert_alerts(alerts, settings=s)

    results = list_alerts_for_municipality("1100205", settings=s)

    assert [r.alert_id for r in results] == ["A", "B"]
    assert all(r.municipality_code == "1100205" for r in results)


# -- _ensure_initialized é chamado uma única vez por path ----------------------

def test_init_database_idempotent(tmp_path):
    s = _make_settings(tmp_path)
    # Garante que o path ainda não foi visto (isolamento entre testes)
    _initialized_paths.discard(s.sqlite_path)

    init_database(s)
    init_database(s)  # segunda chamada deve ser no-op (sem erro)
    # Path deve estar no set após a primeira chamada
    assert s.sqlite_path in _initialized_paths

    # Limpeza para não vazar estado entre testes
    _initialized_paths.discard(s.sqlite_path)
