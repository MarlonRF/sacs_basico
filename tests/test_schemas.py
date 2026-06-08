from datetime import UTC, datetime, timedelta

import pytest

from sacs_core.schemas import AlertRecord, AlertSeverity, AlertStatus


def _base(**overrides):
    now = datetime(2026, 6, 1, tzinfo=UTC)
    defaults = dict(
        alert_id="1100205-2026-06-01",
        municipality_code="1100205",
        municipality_name="Porto Velho",
        uf="ro",
        valid_from=now,
        valid_to=now + timedelta(days=1),
        severity=AlertSeverity.red,
        status=AlertStatus.published,
        temperature_c=36.0,
        heat_index_c=39.2,
        expected_hospitalizations=8.5,
        expected_deaths=0.2,
        model_name="test",
        model_version="0.1.0",
        created_at=now,
    )
    defaults.update(overrides)
    return defaults


def test_alert_contract_accepts_valid_record():
    alert = AlertRecord(**_base())
    assert alert.uf == "RO"  # normalizado para uppercase


def test_alert_contract_rejects_invalid_municipality_code():
    with pytest.raises(ValueError):
        AlertRecord(**_base(municipality_code="ABC"))


# ─── municipality_code validators ────────────────────────────────────────────

@pytest.mark.parametrize("code", ["123456", "12345678", "ABC1234", ""])
def test_invalid_municipality_codes_rejected(code):
    with pytest.raises(ValueError):
        AlertRecord(**_base(municipality_code=code))


def test_municipality_code_with_leading_zeros_is_valid():
    """Código '0123456' tem 7 dígitos — deve ser aceito."""
    alert = AlertRecord(**_base(municipality_code="0123456"))
    assert alert.municipality_code == "0123456"


def test_municipality_code_exactly_7_digits():
    alert = AlertRecord(**_base(municipality_code="1234567"))
    assert alert.municipality_code == "1234567"


# ─── uf validator ─────────────────────────────────────────────────────────────

def test_uf_normalised_to_uppercase():
    alert = AlertRecord(**_base(uf="am"))
    assert alert.uf == "AM"


@pytest.mark.parametrize("uf", ["A", "AMZ", ""])
def test_invalid_uf_length_rejected(uf):
    with pytest.raises(ValueError):
        AlertRecord(**_base(uf=uf))


# ─── valid_to validator ───────────────────────────────────────────────────────

def test_valid_to_equal_valid_from_raises():
    now = datetime(2026, 6, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="valid_to must be after"):
        AlertRecord(**_base(valid_from=now, valid_to=now))


def test_valid_to_before_valid_from_raises():
    now = datetime(2026, 6, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        AlertRecord(**_base(valid_from=now, valid_to=now - timedelta(seconds=1)))


# ─── numeric bounds ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("field", ["expected_hospitalizations", "expected_deaths"])
def test_negative_numeric_fields_raise(field):
    with pytest.raises(ValueError):
        AlertRecord(**_base(**{field: -0.1}))

