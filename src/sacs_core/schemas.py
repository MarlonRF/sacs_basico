"""Shared data contracts for alerts and inference responses."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator


class AlertSeverity(StrEnum):
    green = "green"
    yellow = "yellow"
    orange = "orange"
    red = "red"
    extreme = "extreme"


class AlertStatus(StrEnum):
    draft = "draft"
    pending_review = "pending_review"
    published = "published"
    suppressed = "suppressed"


class AlertRecord(BaseModel):
    alert_id: str
    municipality_code: str
    municipality_name: str
    uf: str = Field(min_length=2, max_length=2)
    valid_from: datetime
    valid_to: datetime
    severity: AlertSeverity
    status: AlertStatus
    temperature_c: float
    heat_index_c: float
    excess_mort_pct: float = 0.0
    expected_hospitalizations: float = Field(ge=0)
    expected_deaths: float = Field(ge=0)
    model_name: str
    model_version: str
    created_at: datetime

    @field_validator("municipality_code")
    @classmethod
    def municipality_code_is_ibge_like(cls, value: str) -> str:
        if not value.isdigit() or len(value) != 7:
            raise ValueError("municipality_code must be a 7-digit IBGE code")
        return value

    @field_validator("uf")
    @classmethod
    def uf_is_uppercase(cls, value: str) -> str:
        return value.upper()

    @field_validator("valid_to")
    @classmethod
    def valid_to_after_valid_from(cls, value: datetime, info) -> datetime:
        valid_from = info.data.get("valid_from")
        if valid_from and value <= valid_from:
            raise ValueError("valid_to must be after valid_from")
        return value


class PredictionRequest(BaseModel):
    municipality_code: str = Field(default="1100205")
    municipality_name: str = Field(default="Porto Velho")
    uf: str = Field(default="RO", min_length=2, max_length=2)
    temperature_c: float = Field(default=36.0)
    relative_humidity_pct: float = Field(default=80.0, ge=0, le=100)
    consecutive_days: int = Field(default=1, ge=0)
    excess_mortality_pct: float = Field(default=0.0)


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str
