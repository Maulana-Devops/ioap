"""Unit tests for the Telegram delivery adapter (no real network)."""

from __future__ import annotations

import json

import httpx
import pytest
from app.adapters.telegram import MAX_MESSAGE_LENGTH, TelegramAdapter
from app.normalize import NormalizedEvent, normalize_alertmanager_payload
from fixtures.alertmanager_payloads import firing_payload, resolved_payload
from fixtures.http import RecordingTransport

DUMMY_TOKEN = "123456:DUMMY-TELEGRAM-TOKEN"
DUMMY_CHAT_ID = "-1001234567890"


def _token_file(tmp_path, value: str = DUMMY_TOKEN):
    path = tmp_path / "telegram_bot_token"
    path.write_text(value, encoding="utf-8")
    return path


def _adapter(
    transport: RecordingTransport,
    token_file,
    *,
    chat_id: str | None = DUMMY_CHAT_ID,
    sleeps: list[float] | None = None,
) -> TelegramAdapter:
    return TelegramAdapter(
        token_file=token_file,
        chat_id=chat_id,
        client=transport.client(),
        sleep=(sleeps if sleeps is not None else []).append,
    )


def _firing_event() -> NormalizedEvent:
    return normalize_alertmanager_payload(firing_payload())


def test_success_sends_expected_request(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200, json={"ok": True})])
    adapter = _adapter(transport, _token_file(tmp_path))

    result = adapter.send(_firing_event())

    assert result.success is True
    assert result.channel == "telegram"
    assert result.attempt == 1
    assert result.http_status == 200
    assert result.error_class is None
    assert result.retryable is False

    request = transport.requests[0]
    body = json.loads(request.content)
    assert request.method == "POST"
    assert request.url.host == "api.telegram.org"
    assert request.url.path == f"/bot{DUMMY_TOKEN}/sendMessage"
    assert body["chat_id"] == DUMMY_CHAT_ID
    assert body["parse_mode"] == "HTML"
    assert "HighCpuUsage" in body["text"]


def test_http_429_then_success_respects_retry_after(tmp_path) -> None:
    transport = RecordingTransport(
        [
            httpx.Response(429, headers={"Retry-After": "0.1"}, json={"ok": False}),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    sleeps: list[float] = []
    adapter = _adapter(transport, _token_file(tmp_path), sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is True
    assert result.attempt == 2
    assert sleeps == [pytest.approx(0.1)]


def test_http_5xx_then_success(tmp_path) -> None:
    transport = RecordingTransport(
        [httpx.Response(503), httpx.Response(200, json={"ok": True})]
    )
    sleeps: list[float] = []
    adapter = _adapter(transport, _token_file(tmp_path), sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is True
    assert result.attempt == 2
    assert sleeps == [0.5]


def test_timeout_then_success(tmp_path) -> None:
    transport = RecordingTransport([httpx.ReadTimeout("read timeout"), httpx.Response(200)])
    sleeps: list[float] = []
    adapter = _adapter(transport, _token_file(tmp_path), sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is True
    assert result.attempt == 2
    assert sleeps == [0.5]


def test_http_400_is_permanent_failure(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(400, json={"ok": False})])
    sleeps: list[float] = []
    adapter = _adapter(transport, _token_file(tmp_path), sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.attempt == 1
    assert result.http_status == 400
    assert result.error_class == "http_error"
    assert result.retryable is False
    assert sleeps == []
    assert len(transport.requests) == 1


def test_missing_token_file_returns_config_error(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    sleeps: list[float] = []
    adapter = _adapter(transport, None, sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.attempt == 1
    assert result.error_class == "config_error"
    assert result.retryable is False
    assert sleeps == []
    assert transport.requests == []


def test_unreadable_token_file_returns_config_error(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, tmp_path)

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.error_class == "config_error"
    assert transport.requests == []


def test_html_is_escaped(tmp_path) -> None:
    payload = firing_payload()
    payload["alerts"][0]["annotations"]["summary"] = "<b>bad</b> & <script>"
    event = normalize_alertmanager_payload(payload)

    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, _token_file(tmp_path))
    adapter.send(event)

    text = json.loads(transport.requests[0].content)["text"]
    assert "&lt;b&gt;bad&lt;/b&gt; &amp; &lt;script&gt;" in text
    assert "<script>" not in text


def test_message_length_is_bounded(tmp_path) -> None:
    payload = firing_payload()
    payload["alerts"][0]["annotations"]["summary"] = "s" * 10_000
    payload["alerts"][0]["annotations"]["description"] = "d" * 10_000
    event = normalize_alertmanager_payload(payload)

    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, _token_file(tmp_path))
    adapter.send(event)

    text = json.loads(transport.requests[0].content)["text"]
    assert len(text) <= MAX_MESSAGE_LENGTH
    assert text.count("<b>") == text.count("</b>")
    assert text.count("<code>") == text.count("</code>")


def test_firing_message_format(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, _token_file(tmp_path))
    adapter.send(normalize_alertmanager_payload(firing_payload()))

    text = json.loads(transport.requests[0].content)["text"]
    assert "FIRING" in text
    assert "HighCpuUsage" in text


def test_resolved_message_format(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(200)])
    adapter = _adapter(transport, _token_file(tmp_path))
    adapter.send(normalize_alertmanager_payload(resolved_payload()))

    text = json.loads(transport.requests[0].content)["text"]
    assert "RESOLVED" in text
    assert "HighCpuUsage" in text


def test_retries_stop_after_max_attempts(tmp_path) -> None:
    transport = RecordingTransport([httpx.Response(500), httpx.Response(500), httpx.Response(500)])
    sleeps: list[float] = []
    adapter = _adapter(transport, _token_file(tmp_path), sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is False
    assert result.attempt == 3
    assert result.http_status == 500
    assert sleeps == [0.5, 1.0]
    assert len(transport.requests) == 3


def test_retry_after_is_clamped(tmp_path) -> None:
    transport = RecordingTransport(
        [
            httpx.Response(429, headers={"Retry-After": "999"}),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    sleeps: list[float] = []
    adapter = _adapter(transport, _token_file(tmp_path), sleeps=sleeps)

    result = adapter.send(_firing_event())

    assert result.success is True
    assert sleeps == [2.0]
