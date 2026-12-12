"""Pydantic models for the Alertmanager webhook payload."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AlertStatus(StrEnum):
    """Alert status values accepted from Alertmanager."""

    FIRING = "firing"
    RESOLVED = "resolved"


class Alert(BaseModel):
    """A single alert inside an Alertmanager webhook payload."""

    model_config = ConfigDict(extra="ignore")

    status: AlertStatus
    labels: dict[str, str]
    annotations: dict[str, str]
    starts_at: datetime = Field(alias="startsAt")
    ends_at: datetime = Field(alias="endsAt")
    generator_url: str | None = Field(default=None, alias="generatorURL")
    fingerprint: str = Field(min_length=1)

    @field_validator("labels")
    @classmethod
    def _require_alertname(cls, labels: dict[str, str]) -> dict[str, str]:
        if not labels.get("alertname"):
            raise ValueError("labels.alertname is required")
        return labels

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must include timezone information")
        return value


class AlertmanagerPayload(BaseModel):
    """Validated subset of the Alertmanager webhook payload."""

    model_config = ConfigDict(extra="ignore")

    version: str = Field(min_length=1)
    group_key: str = Field(alias="groupKey", min_length=1)
    truncated_alerts: int = Field(alias="truncatedAlerts", ge=0)
    status: AlertStatus
    receiver: str = Field(min_length=1)
    group_labels: dict[str, str] = Field(alias="groupLabels")
    common_labels: dict[str, str] = Field(alias="commonLabels")
    common_annotations: dict[str, str] = Field(alias="commonAnnotations")
    external_url: str = Field(alias="externalURL")
    alerts: list[Alert] = Field(min_length=1)
