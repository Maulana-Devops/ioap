"""Unit tests for the generic webhook delivery adapter (no real network)."""

from __future__ import annotations

import json

import httpx
import pytest
from app.adapters.webhook import (
    WEBHOOK_SCHEMA_VERSION,
    WebhookAdapter,
    build_webhook_payload,
)
from app.normalize import NormalizedEvent, normalize_alertmanager_payload
from fixtures.alertmanager_payloads import firing_payload
from fixtures.http import RecordingTransport

DUMMY_ENDPOINT = "https://hooks.example.invalid/ioap/alerts"
DUMMY_WEBHOOK_SECRET = "DUMMY-WEBHOOK-SECRET-123"


def _token_file(tmp_path, value: str = DUMMY_WEBHOOK_SECRET):
    path = tmp_path / "webhook_token"
    path.write_text(value, encoding="utf-8")
    return path


def _adapter(
    transport: RecordingTransport,
    *,
    url: str | None = DUMMY_ENDPOINT,
    token_file=None,
    sleeps: list[float] | None = None,
) -> WebhookAdapter:
    return WebhookAdapter(
        url=url,
        token_file=token_file,
        client=transport.client(),
        sleep=(sleeps if sleeps is not None else []).append,
    )


def _firing_event() -> NormalizedEvent:
    return normalize_alertmanager_payload(firing_payload())


def test_success_returns_result(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(202)])
    adapter = _adapter(transport, token_file=_token_file(tmp_path))

    result = adapter.send(_firing_event())

    assert result.success is True
    assert result.channel == "webhook"
    assert result.attempt == 1
    assert result.http_status == 202
    assert result.error_class is None
    assert result.retryable is False


def test_payload_matches_normalized_event(tmp_path) -> None:
    event = _firing_event()
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport)
    adapter.send(event)

    assert json.loads(transport.requests[0].content) == build_webhook_payload(event)
    payload = json.loads(transport.requests[0].content)
    assert payload["schema"] == WEBHOOK_SCHEMA_VERSION
    assert payload["event_id"] == event.event_id
    assert payload["alertname"] == event.alertname
    assert payload["status"] == event.status
    assert payload["starts_at"] == event.starts_at.isoformat()
    assert payload["ends_at"] == event.ends_at.isoformat()
    assert payload["fingerprints"] == list(event.fingerprints)


def test_authorization_header_is_sent_when_configured(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, token_file=_token_file(tmp_path))
    adapter.send(_firing_event())

    assert transport.requests[0].headers["Authorization"] == f"Bearer {DUMMY_WEBHOOK_SECRET}"


def test_no_authorization_header_without_token(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport)
    adapter.send(_firing_event())

    assert "Authorization" not in transport.requests[0].headers


def test_http_429_then_success(tmp_path) -> None:
    transport = RecordingTransport(
        [httpx.Response(429, headers={"Retry-After": "0.1"}), httpx.Response(200)]
    )
    sleeps: list[float] = []
    adapter = _adapter(transport, sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is True
    assert result.attempt == 2
    assert sleeps == [pytest.approx(0.1)]


def test_http_5xx_then_success(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(500), httpx.Response(200)])
    sleeps: list[float] = []
    adapter = _adapter(transport, sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is True
    assert result.attempt == 2
    assert sleeps == [0.5]


def test_timeout_then_success(tmp_path) -> None:
    transport = RecordingTransport([httpx.ConnectTimeout("connect timeout"), httpx.Response(200)])
    sleeps: list[float] = []
    adapter = _adapter(transport, sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is True
    assert result.attempt == 2
    assert sleeps == [0.5]


def test_http_400_is_permanent_failure(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(400)])
    sleeps: list[float] = []
    adapter = _adapter(transport, sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.attempt == 1
    assert result.http_status == 400
    assert result.error_class == "http_error"
    assert result.retryable is False
    assert sleeps == []
    assert len(transport.requests) == 1


def test_missing_url_returns_config_error(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, url=None)

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.error_class == "config_error"
    assert result.retryable is False
    assert transport.requests == []


def test_invalid_url_returns_config_error(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, url="not-a-url")

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.error_class == "config_error"
    assert transport.requests == []


def test_missing_token_file_returns_config_error(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, token_file=tmp_path / "missing")

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.error_class == "config_error"
    assert transport.requests == []


def test_retries_stop_after_max_attempts(tmp_path) -> None:
    transport = RecordingTransport(
        [httpx.Response(500), httpx.Response(500), httpx.Response(500), httpx.Response(500)]
    )
    sleeps: list[float] = []
    adapter = _adapter(transport, sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.attempt == 3
    assert result.error_class == "http_error"
    assert result.retryable is True
    assert sleeps == [0.5, 1.0]
    assert len(transport.requests) == 3
