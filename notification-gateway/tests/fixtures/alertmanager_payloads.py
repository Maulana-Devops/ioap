"""Synthetic Alertmanager webhook payloads for unit tests."""

from __future__ import annotations

from typing import Any

DEFAULT_STARTS_AT = "2026-12-09T10:00:00Z"
DEFAULT_ENDS_AT = "2026-12-09T10:10:00Z"


def make_alert(
    *,
    status: str = "firing",
    fingerprint: str = "fp-001",
    alertname: str = "HighCpuUsage",
    severity: str = "warning",
    instance: str = "node-exporter:9100",
    annotations: dict[str, str] | None = None,
    starts_at: str = DEFAULT_STARTS_AT,
    ends_at: str = DEFAULT_ENDS_AT,
) -> dict[str, Any]:
    return {
        "status": status,
        "labels": {
            "alertname": alertname,
            "severity": severity,
            "instance": instance,
        },
        "annotations": (
            annotations
            if annotations is not None
            else {
                "summary": "CPU usage is high",
                "description": "CPU usage is above 85% for more than 5 minutes.",
            }
        ),
        "startsAt": starts_at,
        "endsAt": ends_at,
        "generatorURL": "http://localhost:9090/graph?g0.expr=up",
        "fingerprint": fingerprint,
    }


def make_payload(
    *,
    status: str = "firing",
    alerts: list[dict[str, Any]] | None = None,
    common_annotations: dict[str, str] | None = None,
    group_key: str = '{}:{alertname="HighCpuUsage"}',
) -> dict[str, Any]:
    alert_list = alerts if alerts is not None else [make_alert(status=status)]
    return {
        "version": "4",
        "groupKey": group_key,
        "truncatedAlerts": 0,
        "status": status,
        "receiver": "telegram-default",
        "groupLabels": {"alertname": "HighCpuUsage"},
        "commonLabels": {
            "alertname": "HighCpuUsage",
            "severity": "warning",
            "instance": "node-exporter:9100",
        },
        "commonAnnotations": (
            common_annotations
            if common_annotations is not None
            else {
                "summary": "Common summary",
                "description": "Common description",
            }
        ),
        "externalURL": "http://localhost:9093",
        "alerts": alert_list,
    }


def firing_payload() -> dict[str, Any]:
    return make_payload()


def resolved_payload() -> dict[str, Any]:
    return make_payload(
        status="resolved",
        alerts=[
            make_alert(
                status="resolved",
                ends_at="2026-12-09T10:20:00Z",
            )
        ],
    )


def multi_alert_payload() -> dict[str, Any]:
    return make_payload(
        alerts=[
            make_alert(
                fingerprint="fp-003",
                starts_at="2026-12-09T10:05:00Z",
                ends_at="2026-12-09T10:15:00Z",
            ),
            make_alert(
                fingerprint="fp-002",
                starts_at="2026-12-09T10:00:00Z",
                ends_at="2026-12-09T10:10:00Z",
            ),
        ]
    )


def payload_with_common_annotations() -> dict[str, Any]:
    return make_payload(
        alerts=[make_alert(annotations={})],
        common_annotations={
            "summary": "Common summary",
            "description": "Common description",
        },
    )


def payload_missing_alertname() -> dict[str, Any]:
    payload = firing_payload()
    del payload["alerts"][0]["labels"]["alertname"]
    return payload


def payload_empty_alerts() -> dict[str, Any]:
    payload = firing_payload()
    payload["alerts"] = []
    return payload


def payload_invalid_status() -> dict[str, Any]:
    payload = firing_payload()
    payload["status"] = "unknown"
    return payload


def payload_invalid_alert_status() -> dict[str, Any]:
    payload = firing_payload()
    payload["alerts"][0]["status"] = "unknown"
    return payload


def payload_invalid_timestamp() -> dict[str, Any]:
    payload = firing_payload()
    payload["alerts"][0]["startsAt"] = "not-a-timestamp"
    return payload


def payload_naive_timestamp() -> dict[str, Any]:
    payload = firing_payload()
    payload["alerts"][0]["startsAt"] = "2026-12-09T10:00:00"
    return payload
