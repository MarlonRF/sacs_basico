from fastapi.testclient import TestClient

from sacs_core.config import get_settings
from sacs_core.synthetic import seed_database
from services.inference.main import app


def test_health_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("SACS_DATABASE_URL", f"sqlite:///{tmp_path / 'sacs.sqlite'}")
    get_settings.cache_clear()

    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_latest_alert_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("SACS_DATABASE_URL", f"sqlite:///{tmp_path / 'sacs.sqlite'}")
    monkeypatch.setenv("SACS_SYNTHETIC_DAYS", "1")
    monkeypatch.setenv("SACS_SYNTHETIC_MUNICIPALITIES", "1")
    get_settings.cache_clear()
    seed_database()

    client = TestClient(app)
    response = client.get("/alerts/latest")

    assert response.status_code == 200
    payload = response.json()
    assert payload["municipality_code"] == "1100205"


def test_predict_endpoint_persists_alert(monkeypatch, tmp_path):
    monkeypatch.setenv("SACS_DATABASE_URL", f"sqlite:///{tmp_path / 'sacs.sqlite'}")
    get_settings.cache_clear()

    client = TestClient(app)
    response = client.post(
        "/predict",
        json={
            "municipality_code": "1100205",
            "municipality_name": "Porto Velho",
            "uf": "RO",
            "temperature_c": 36.0,
            "relative_humidity_pct": 82.0,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["severity"] in {"orange", "red", "extreme"}

