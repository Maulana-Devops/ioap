"""Unit tests for the shared delivery contract and retry engine."""

from __future__ import annotations

import dataclasses

import httpx
import pytest
from app.adapters.base import (
    AdapterConfigurationError,
    BaseAdapter,
    DeliveryResult,
    RetryPolicy,
    read_secret_file,
)
from app.normalize import NormalizedEvent, normalize_alertmanager_payload
from fixtures.alertmanager_payloads import firing_payload


def _event() -> NormalizedEvent:
    return normalize_alertmanager_payload(firing_payload())


class _OkAdapter(BaseAdapter):
    channel = "dummy"

    def _send_once(self, event: NormalizedEvent) -> httpx.Response:
        return httpx.Response(200)


class _ConfigErrorAdapter(BaseAdapter):
    channel = "dummy"

    def _send_once(self, event: NormalizedEvent) -> httpx.Response:
        raise AdapterConfigurationError("missing local configuration")


class _SequenceAdapter(BaseAdapter):
    channel = "dummy"

    def __init__(self, statuses: list[int], **kwargs) -> None:
        super().__init__(**kwargs)
        self._statuses = list(statuses)

    def _send_once(self, event: NormalizedEvent) -> httpx.Response:
        return httpx.Response(self._statuses.pop(0))


def test_delivery_result_exposes_contract_and_no_credentials() -> None:
    fields = {item.name for item in dataclasses.fields(DeliveryResult)}

    assert {
        "success",
        "channel",
        "attempt",
        "http_status",
        "latency_ms",
        "error_class",
        "retryable",
    } <= fields
    assert fields.isdisjoint(
        {"token", "chat_id", "headers", "body", "response_body", "url", "secret"}
    )


def test_successful_attempt_returns_success_result() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    adapter = _OkAdapter(client=client)
    result = adapter.send(_event())

    assert result.success is True
    assert result.channel == "dummy"
    assert result.attempt == 1
    assert result.http_status == 200
    assert result.error_class is None
    assert result.retryable is False
    assert result.latency_ms >= 0


def test_configuration_error_is_not_retried() -> None:
    sleeps: list[float] = []
    adapter = _ConfigErrorAdapter(
        client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
        sleep=sleeps.append,
    )
    result = adapter.send(_event())

    assert result.success is False
    assert result.error_class == "config_error"
    assert result.retryable is False
    assert result.attempt == 1
    assert result.http_status is None
    assert sleeps == []


def test_transient_failure_is_retried_then_succeeds() -> None:
    sleeps: list[float] = []
    adapter = _SequenceAdapter(
        [500, 503, 200],
        client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
        sleep=sleeps.append,
    )
    result = adapter.send(_event())

    assert result.success is True
    assert result.attempt == 3
    assert sleeps == [0.5, 1.0]


def test_retries_stop_after_max_attempts() -> None:
    sleeps: list[float] = []
    adapter = _SequenceAdapter(
        [500, 500, 500, 500],
        client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
        sleep=sleeps.append,
    )
    result = adapter.send(_event())

    assert result.success is False
    assert result.attempt == 3
    assert result.http_status == 500
    assert result.error_class == "http_error"
    assert result.retryable is True
    assert sleeps == [0.5, 1.0]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_attempts": 0},
        {"max_attempts": -1},
        {"timeout_seconds": 0},
        {"backoff_seconds": (-0.1,)},
        {"max_total_backoff_seconds": -1},
        {"max_retry_after_seconds": 0},
    ],
)
def test_retry_policy_rejects_invalid_values(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        RetryPolicy(**kwargs)  # type: ignore[arg-type]


def test_retry_policy_backoff_schedule() -> None:
    policy = RetryPolicy(backoff_seconds=(0.5, 1.0))

    assert policy.delay_for(1, None) == 0.5
    assert policy.delay_for(2, None) == 1.0
    assert policy.delay_for(3, None) == 1.0


def test_retry_policy_uses_and_clamps_retry_after() -> None:
    policy = RetryPolicy(max_retry_after_seconds=2.0)

    assert policy.delay_for(1, 0.25) == 0.25
    assert policy.delay_for(1, 99.0) == 2.0
    assert policy.delay_for(1, -5.0) == 0.0


def test_extract_retry_after_from_header_and_json() -> None:
    header_response = httpx.Response(429, headers={"Retry-After": "0.4"})
    json_response = httpx.Response(429, json={"parameters": {"retry_after": 0.75}})
    invalid_response = httpx.Response(429, json={"parameters": {"retry_after": "soon"}})

    assert BaseAdapter._extract_retry_after(header_response) == 0.4
    assert BaseAdapter._extract_retry_after(json_response) == 0.75
    assert BaseAdapter._extract_retry_after(invalid_response) is None


def test_read_secret_file_strips_value(tmp_path) -> None:
    path = tmp_path / "token"
    path.write_text("  dummy-secret\n", encoding="utf-8")

    assert read_secret_file(path, label="token") == "dummy-secret"


def test_read_secret_file_rejects_missing_path() -> None:
    with pytest.raises(AdapterConfigurationError):
        read_secret_file(None, label="token")


def test_read_secret_file_rejects_missing_file(tmp_path) -> None:
    with pytest.raises(AdapterConfigurationError):
        read_secret_file(tmp_path / "missing", label="token")


def test_read_secret_file_rejects_directory(tmp_path) -> None:
    with pytest.raises(AdapterConfigurationError):
        read_secret_file(tmp_path, label="token")


def test_read_secret_file_rejects_empty_file(tmp_path) -> None:
    path = tmp_path / "token"
    path.write_text("   \n", encoding="utf-8")

    with pytest.raises(AdapterConfigurationError):
        read_secret_file(path, label="token")
