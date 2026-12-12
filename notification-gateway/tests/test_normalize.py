"""Unit tests for Alertmanager payload validation and normalization."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from app.normalize import normalize_alertmanager_payload
from fixtures.alertmanager_payloads import (
    firing_payload,
    multi_alert_payload,
    payload_empty_alerts,
    payload_invalid_alert_status,
    payload_invalid_status,
    payload_invalid_timestamp,
    payload_missing_alertname,
    payload_naive_timestamp,
    payload_with_common_annotations,
    resolved_payload,
)
from pydantic import ValidationError


def _utc(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 9, hour, minute, tzinfo=UTC)


def test_valid_firing_payload_is_normalized() -> None:
    event = normalize_alertmanager_payload(firing_payload())

    assert event.status == "firing"
    assert event.alertname == "HighCpuUsage"
    assert event.severity == "warning"
    assert event.instance == "node-exporter:9100"
    assert event.summary == "CPU usage is high"
    assert event.description == "CPU usage is above 85% for more than 5 minutes."
    assert event.alert_count == 1
    assert event.fingerprints == ("fp-001",)
    assert event.starts_at == _utc(10)
    assert event.ends_at == _utc(10, 10)
    assert len(event.event_id) == 64


def test_valid_resolved_payload_is_normalized() -> None:
    event = normalize_alertmanager_payload(resolved_payload())

    assert event.status == "resolved"
    assert event.alert_count == 1
    assert event.ends_at == _utc(10, 20)


def test_multiple_alerts_in_one_group_are_aggregated() -> None:
    event = normalize_alertmanager_payload(multi_alert_payload())

    assert event.alert_count == 2
    assert event.fingerprints == ("fp-002", "fp-003")
    assert event.starts_at == _utc(10)
    assert event.ends_at == _utc(10, 15)


def test_alert_annotations_are_used_before_common_annotations() -> None:
    event = normalize_alertmanager_payload(firing_payload())

    assert event.summary == "CPU usage is high"
    assert event.description == "CPU usage is above 85% for more than 5 minutes."


def test_common_annotations_are_used_as_fallback() -> None:
    event = normalize_alertmanager_payload(payload_with_common_annotations())

    assert event.summary == "Common summary"
    assert event.description == "Common description"


def test_missing_alertname_is_rejected() -> None:
    with pytest.raises(ValidationError, match="alertname"):
        normalize_alertmanager_payload(payload_missing_alertname())


def test_empty_alerts_are_rejected() -> None:
    with pytest.raises(ValidationError):
        normalize_alertmanager_payload(payload_empty_alerts())


def test_invalid_payload_status_is_rejected() -> None:
    with pytest.raises(ValidationError):
        normalize_alertmanager_payload(payload_invalid_status())


def test_invalid_alert_status_is_rejected() -> None:
    with pytest.raises(ValidationError):
        normalize_alertmanager_payload(payload_invalid_alert_status())


def test_invalid_timestamp_is_rejected() -> None:
    with pytest.raises(ValidationError):
        normalize_alertmanager_payload(payload_invalid_timestamp())


def test_naive_timestamp_is_rejected() -> None:
    with pytest.raises(ValidationError):
        normalize_alertmanager_payload(payload_naive_timestamp())


def test_event_id_is_deterministic() -> None:
    first = normalize_alertmanager_payload(firing_payload())
    second = normalize_alertmanager_payload(firing_payload())

    assert first.event_id == second.event_id


def test_event_id_changes_when_status_changes() -> None:
    firing = normalize_alertmanager_payload(firing_payload())
    resolved = normalize_alertmanager_payload(resolved_payload())

    assert firing.event_id != resolved.event_id


def test_event_id_is_stable_when_fingerprint_order_changes() -> None:
    payload = multi_alert_payload()
    first = normalize_alertmanager_payload(payload)

    payload["alerts"].reverse()
    second = normalize_alertmanager_payload(payload)

    assert first.fingerprints == second.fingerprints
    assert first.event_id == second.event_id
