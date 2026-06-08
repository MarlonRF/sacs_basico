"""Mock inference API for the synthetic SACS MVP."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI

from sacs_core import hhws
from sacs_core.config import get_settings
from sacs_core.db import latest_alert, list_alerts, upsert_alerts
from sacs_core.schemas import (
    AlertRecord,
    AlertSeverity,
    AlertStatus,
    HealthResponse,
    PredictionRequest,
)

app = FastAPI(
    title="SACS-Amazonia synthetic inference API",
    version="0.1.0",
)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(status="ok", service="inference", environment=settings.env)


@app.get("/alerts", response_model=list[AlertRecord])
def get_alerts(limit: int = 50) -> list[AlertRecord]:
    return list_alerts(limit=limit)


@app.get("/alerts/latest", response_model=AlertRecord | None)
def get_latest_alert() -> AlertRecord | None:
    return latest_alert()


@app.post("/predict", response_model=AlertRecord)
def predict(request: PredictionRequest) -> AlertRecord:
    settings = get_settings()
    heat_index = hhws.heat_index_steadman(
        request.temperature_c,
        request.relative_humidity_pct,
    )
    level = hhws.classify_alert_level(
        heat_index=heat_index,
        rh_pct=request.relative_humidity_pct,
        consecutive_days=request.consecutive_days,
        excess_mort_pct=request.excess_mortality_pct,
        threshold_pct=0.0,
    )
    severity = AlertSeverity(hhws.SEVERITY_FROM_LEVEL[level])
    now = datetime.now(tz=UTC).replace(microsecond=0)
    multiplier = {
        AlertSeverity.green: 0.4,
        AlertSeverity.yellow: 0.8,
        AlertSeverity.orange: 1.5,
        AlertSeverity.red: 2.6,
        AlertSeverity.extreme: 3.7,
    }[severity]
    alert = AlertRecord(
        alert_id=f"pred-{request.municipality_code}-{now.strftime('%Y%m%d%H%M%S')}",
        municipality_code=request.municipality_code,
        municipality_name=request.municipality_name,
        uf=request.uf,
        valid_from=now,
        valid_to=now + timedelta(days=1),
        severity=severity,
        status=_status_for_severity(severity, settings.alert_autopublish_max_severity),
        temperature_c=round(request.temperature_c, 1),
        heat_index_c=round(heat_index, 1),
        excess_mort_pct=round(request.excess_mortality_pct, 2),
        expected_hospitalizations=round(4.0 * multiplier, 2),
        expected_deaths=round(0.18 * multiplier, 3),
        model_name="hhws_rule_v1",
        model_version="0.1.0",
        created_at=now,
    )
    upsert_alerts([alert])
    return alert


def _status_for_severity(
    severity: AlertSeverity,
    autopublish_max_severity: str,
) -> AlertStatus:
    severity_order = {
        AlertSeverity.green: 0,
        AlertSeverity.yellow: 1,
        AlertSeverity.orange: 2,
        AlertSeverity.red: 3,
        AlertSeverity.extreme: 4,
    }
    max_severity = AlertSeverity(autopublish_max_severity)
    if severity_order[severity] > severity_order[max_severity]:
        return AlertStatus.pending_review
    return AlertStatus.published
