"""Deterministic synthetic data for panel-first development."""

from __future__ import annotations

import argparse
import math
import random
from datetime import UTC, datetime, timedelta

from sacs_core import hhws
from sacs_core.config import Settings, get_settings
from sacs_core.db import init_database, upsert_alerts
from sacs_core.schemas import AlertRecord, AlertSeverity, AlertStatus

AMAZON_MUNICIPALITIES = [
    ("1100205", "Porto Velho", "RO"),
    ("1302603", "Manaus", "AM"),
    ("1501402", "Belem", "PA"),
    ("1600303", "Macapa", "AP"),
    ("1721000", "Palmas", "TO"),
    ("1400100", "Boa Vista", "RR"),
    ("1200401", "Rio Branco", "AC"),
    ("5103403", "Cuiaba", "MT"),
    ("2111300", "Sao Luis", "MA"),
    ("1505536", "Paragominas", "PA"),
    ("1303403", "Parintins", "AM"),
    ("1100122", "Ji-Parana", "RO"),
]


def generate_alerts(
    seed: int = 20260604,
    days: int = 45,
    municipalities: int = 12,
) -> list[AlertRecord]:
    rng = random.Random(seed)
    selected = AMAZON_MUNICIPALITIES[:municipalities]
    base = datetime(2026, 6, 1, tzinfo=UTC)
    alerts: list[AlertRecord] = []

    for municipality_idx, (code, name, uf) in enumerate(selected):
        series = _weather_series(days, municipality_idx, rng)
        heat_indexes = [
            hhws.heat_index_steadman(row["temperature_c"], row["relative_humidity_pct"])
            for row in series
        ]
        threshold = hhws.heat_threshold(heat_indexes, 90)
        exceedances: list[bool] = []

        for day, row in enumerate(series):
            heat_index = heat_indexes[day]
            exceeds = heat_index > threshold
            exceedances.append(exceeds)
            consecutive_days = hhws.consecutive_exceedances(exceedances)
            threshold_pct = _threshold_pct(heat_index, threshold)
            excess_mortality_pct = _excess_mortality_pct(
                heat_index=heat_index,
                threshold=threshold,
                consecutive_days=consecutive_days,
            )
            level = hhws.classify_alert_level(
                heat_index=heat_index,
                rh_pct=row["relative_humidity_pct"],
                consecutive_days=consecutive_days,
                excess_mort_pct=excess_mortality_pct,
                threshold_pct=threshold_pct,
            )
            severity = AlertSeverity(hhws.SEVERITY_FROM_LEVEL[level])
            multiplier = {
                AlertSeverity.green: 0.4,
                AlertSeverity.yellow: 0.8,
                AlertSeverity.orange: 1.4,
                AlertSeverity.red: 2.4,
                AlertSeverity.extreme: 3.4,
            }[severity]
            hospitalizations = max(0.0, rng.gauss(4.0 * multiplier, 0.8))
            deaths = max(0.0, rng.gauss(0.18 * multiplier, 0.08))
            valid_from = base + timedelta(days=day)
            alert_id = f"{code}-{valid_from.date().isoformat()}"
            alerts.append(
                AlertRecord(
                    alert_id=alert_id,
                    municipality_code=code,
                    municipality_name=name,
                    uf=uf,
                    valid_from=valid_from,
                    valid_to=valid_from + timedelta(days=1),
                    severity=severity,
                    status=AlertStatus.published if severity != AlertSeverity.green else AlertStatus.draft,
                    temperature_c=round(row["temperature_c"], 1),
                    heat_index_c=round(heat_index, 1),
                    excess_mort_pct=round(excess_mortality_pct, 2),
                    expected_hospitalizations=round(hospitalizations, 2),
                    expected_deaths=round(deaths, 3),
                    model_name="hhws_rule_v1",
                    model_version="0.1.0",
                    created_at=valid_from + timedelta(hours=6),
                )
            )
    return alerts


def seed_database(settings: Settings | None = None) -> int:
    settings = settings or get_settings()
    init_database(settings)
    alerts = generate_alerts(
        seed=settings.synthetic_seed,
        days=settings.synthetic_days,
        municipalities=settings.synthetic_municipalities,
    )
    return upsert_alerts(alerts, settings)


def _weather_series(
    days: int,
    municipality_idx: int,
    rng: random.Random,
) -> list[dict[str, float]]:
    target_profile = municipality_idx % 5
    series: list[dict[str, float]] = []
    for day in range(days):
        seasonal = math.sin(day / 6.0 + municipality_idx * 0.35) * 1.5
        temperature = 30.5 + seasonal + rng.uniform(-1.0, 1.0)
        humidity = 68.0 + rng.uniform(-5.0, 6.0)
        boost = _heatwave_boost(target_profile, day)
        series.append(
            {
                "temperature_c": min(48.0, temperature + boost),
                "relative_humidity_pct": min(96.0, humidity + boost * 1.6),
            }
        )
    return series


def _heatwave_boost(target_profile: int, day: int) -> float:
    if target_profile == 1 and day == 8:
        return 4.0
    if target_profile == 2 and 12 <= day <= 13:
        return 5.0
    if target_profile == 3 and 18 <= day <= 20:
        return 6.5
    if target_profile == 4 and 26 <= day <= 30:
        return 8.0
    return 0.0


def _threshold_pct(heat_index: float, threshold: float) -> float:
    if threshold <= 0:
        return 0.0
    return max(0.0, (heat_index - threshold) / threshold * 100.0)


def _excess_mortality_pct(
    heat_index: float,
    threshold: float,
    consecutive_days: int,
) -> float:
    if heat_index <= threshold:
        return 0.0
    return max(0.0, (heat_index - threshold) * 2.5 + consecutive_days * 3.0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the local SACS SQLite database.")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--days", type=int, default=None)
    parser.add_argument("--municipalities", type=int, default=None)
    args = parser.parse_args()

    settings = get_settings()
    if args.seed is not None or args.days is not None or args.municipalities is not None:
        settings = Settings(
            env=settings.env,
            database_url=settings.database_url,
            synthetic_seed=args.seed if args.seed is not None else settings.synthetic_seed,
            synthetic_days=args.days if args.days is not None else settings.synthetic_days,
            synthetic_municipalities=(
                args.municipalities
                if args.municipalities is not None
                else settings.synthetic_municipalities
            ),
            api_host=settings.api_host,
            api_port=settings.api_port,
            panel_host=settings.panel_host,
            panel_port=settings.panel_port,
            mlflow_tracking_uri=settings.mlflow_tracking_uri,
            alert_autopublish_max_severity=settings.alert_autopublish_max_severity,
        )
    count = seed_database(settings)
    print(f"Seeded {count} synthetic alerts into {settings.sqlite_path}")


if __name__ == "__main__":
    main()
