"""Redaction and structured logging tests using dummy credentials only."""

from __future__ import annotations

import io
import json
import logging

import httpx
from app.adapters.telegram import TelegramAdapter
from app.adapters.webhook import WebhookAdapter
from app.config import GatewayConfig
from app.normalize import normalize_alertmanager_payload
from app.observability import (
    ALLOWED_DELIVERY_FIELDS,
    configure_logging,
    sanitize_exception,
    sanitize_text,
)
from fixtures.alertmanager_payloads import firing_payload
from fixtures.http import RecordingTransport

DUMMY_TOKEN = "987654:DUMMY-TELEGRAM-SECRET"
DUMMY_CHAT_ID = "-1009999999999"
DUMMY_WEBHOOK_SECRET = "DUMMY-WEBHOOK-SECRET-123"
DUMMY_ENDPOINT_SECRET = "DUMMY-ENDPOINT-SECRET"
DUMMY_QUERY_SECRET = "DUMMY-QUERY-SECRET"
DUMMY_ENDPOINT = (
    f"https://hooks.example.invalid/services/{DUMMY_ENDPOINT_SECRET}"
    f"?token={DUMMY_QUERY_SECRET}"
)


def _event():
    return normalize_alertmanager_payload(firing_payload())


def _write(path, value: str):
    path.write_text(value, encoding="utf-8")
    return path


def test_telegram_delivery_log_has_no_credentials(tmp_path) -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)

    token_path = _write(tmp_path / "telegram_token", DUMMY_TOKEN)
    transport = RecordingTransport([httpx.Response(200)])
    adapter = TelegramAdapter(
        token_file=token_path,
        chat_id=DUMMY_CHAT_ID,
        client=transport.client(),
        sleep=lambda _: None,
    )
    adapter.send(_event())

    output = stream.getvalue()
    assert DUMMY_TOKEN not in output
    assert DUMMY_CHAT_ID not in output
    assert "api.telegram.org" not in output
    assert "/bot" not in output
    assert "Authorization" not in output


def test_webhook_delivery_log_has_no_endpoint_or_secret(tmp_path) -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)

    token_path = _write(tmp_path / "webhook_token", DUMMY_WEBHOOK_SECRET)
    transport = RecordingTransport([httpx.Response(200)])
    adapter = WebhookAdapter(
        url=DUMMY_ENDPOINT,
        token_file=token_path,
        client=transport.client(),
        sleep=lambda _: None,
    )
    adapter.send(_event())

    output = stream.getvalue()
    assert DUMMY_WEBHOOK_SECRET not in output
    assert DUMMY_ENDPOINT_SECRET not in output
    assert DUMMY_QUERY_SECRET not in output
    assert "hooks.example.invalid" not in output
    assert "Authorization" not in output


def test_network_error_message_is_not_logged(tmp_path) -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)

    token_path = _write(tmp_path / "telegram_token", DUMMY_TOKEN)
    error = httpx.ConnectError(
        f"failed to reach https://api.telegram.org/bot{DUMMY_TOKEN}/sendMessage"
    )
    transport = RecordingTransport([error])
    adapter = TelegramAdapter(
        token_file=token_path,
        chat_id=DUMMY_CHAT_ID,
        client=transport.client(),
        sleep=lambda _: None,
    )
    result = adapter.send(_event())

    assert result.success is False
    assert result.error_class == "network_error"
    output = stream.getvalue()
    assert DUMMY_TOKEN not in output
    assert "api.telegram.org" not in output


def test_unreadable_token_file_does_not_leak_path_or_content(tmp_path) -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)

    token_dir = tmp_path / f"token-{DUMMY_TOKEN}"
    token_dir.mkdir()
    transport = RecordingTransport([httpx.Response(200)])
    adapter = TelegramAdapter(
        token_file=token_dir,
        chat_id=DUMMY_CHAT_ID,
        client=transport.client(),
        sleep=lambda _: None,
    )
    result = adapter.send(_event())

    assert result.success is False
    assert result.error_class == "config_error"
    output = stream.getvalue()
    assert DUMMY_TOKEN not in output
    assert str(token_dir) not in output


def test_sanitize_exception_removes_sensitive_url_parts() -> None:
    exc = httpx.ConnectError(
        f"cannot reach https://api.telegram.org/bot{DUMMY_TOKEN}/sendMessage"
        f"?chat_id={DUMMY_CHAT_ID}"
    )

    text = sanitize_exception(exc, secrets=[DUMMY_TOKEN, DUMMY_CHAT_ID])

    assert "ConnectError" in text
    assert DUMMY_TOKEN not in text
    assert DUMMY_CHAT_ID not in text
    assert "bot***" in text


def test_sanitize_text_redacts_bearer_tokens() -> None:
    text = sanitize_text(f"Authorization: Bearer {DUMMY_WEBHOOK_SECRET}")

    assert DUMMY_WEBHOOK_SECRET not in text
    assert "Bearer ***" in text


def test_sanitize_text_redacts_query_strings() -> None:
    text = sanitize_text("POST https://example.invalid/hook?token=DUMMY-QUERY-SECRET")

    assert "DUMMY-QUERY-SECRET" not in text
    assert "?***" in text


def test_sanitize_text_redacts_known_secrets() -> None:
    text = sanitize_text(f"secret={DUMMY_WEBHOOK_SECRET}", secrets=[DUMMY_WEBHOOK_SECRET])

    assert text == "secret=***"


def test_delivery_log_only_contains_allowlisted_fields(tmp_path) -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)

    token_path = _write(tmp_path / "telegram_token", DUMMY_TOKEN)
    transport = RecordingTransport([httpx.Response(200)])
    adapter = TelegramAdapter(
        token_file=token_path,
        chat_id=DUMMY_CHAT_ID,
        client=transport.client(),
        sleep=lambda _: None,
    )
    adapter.send(_event())

    records = [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
    assert records
    allowed = set(ALLOWED_DELIVERY_FIELDS) | {"timestamp", "level"}
    for record in records:
        assert set(record) <= allowed
        assert "message" not in record
        assert "request" not in record
        assert "response" not in record


def test_configure_logging_quiets_http_clients() -> None:
    configure_logging("INFO", stream=io.StringIO())

    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_gateway_config_repr_hides_sensitive_fields() -> None:
    config = GatewayConfig(
        telegram_chat_id=DUMMY_CHAT_ID,
        generic_webhook_url=DUMMY_ENDPOINT,
    )

    rendered = repr(config)
    assert DUMMY_CHAT_ID not in rendered
    assert DUMMY_ENDPOINT not in rendered
