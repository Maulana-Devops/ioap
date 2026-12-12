"""Normalize validated Alertmanager payloads into IOAP internal events."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.models import AlertmanagerPayload


@dataclass(frozen=True, slots=True)
class NormalizedEvent:
    """Internal, channel-neutral representation of an Alertmanager group."""

    event_id: str
    alertname: str
    severity: str | None
    instance: str | None
    status: str
    summary: str | None
    description: str | None
    starts_at: datetime
    ends_at: datetime
    alert_count: int
    fingerprints: tuple[str, ...]


def normalize_payload(payload: AlertmanagerPayload) -> NormalizedEvent:
    """Normalize an already-validated Alertmanager payload."""

    alerts = payload.alerts
    primary = alerts[0]
    fingerprints = tuple(sorted({alert.fingerprint for alert in alerts}))

    summary = primary.annotations.get("summary") or payload.common_annotations.get("summary")
    description = primary.annotations.get("description") or payload.common_annotations.get(
        "description"
    )

    return NormalizedEvent(
        event_id=_build_event_id(payload.group_key, payload.status.value, fingerprints),
        alertname=primary.labels["alertname"],
        severity=primary.labels.get("severity") or payload.common_labels.get("severity"),
        instance=primary.labels.get("instance") or payload.common_labels.get("instance"),
        status=payload.status.value,
        summary=summary,
        description=description,
        starts_at=min(alert.starts_at for alert in alerts),
        ends_at=max(alert.ends_at for alert in alerts),
        alert_count=len(alerts),
        fingerprints=fingerprints,
    )


def normalize_alertmanager_payload(data: Mapping[str, Any]) -> NormalizedEvent:
    """Validate raw webhook data and normalize it into an internal event."""

    return normalize_payload(AlertmanagerPayload.model_validate(data))


def _build_event_id(group_key: str, status: str, fingerprints: tuple[str, ...]) -> str:
    canonical = json.dumps(
        {
            "fingerprints": list(fingerprints),
            "group_key": group_key,
            "status": status,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
