"""Configuration for the IOAP Notification Gateway.

This module intentionally does not load ``.env`` files and never reads secret
contents. Paths to future secret files are represented as paths only; adapters
will read them in a later stage.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

_DEFAULT_HOST = "0.0.0.0"
_DEFAULT_PORT = 8080
_DEFAULT_MAX_PAYLOAD_BYTES = 1_048_576
_DEFAULT_MAX_ALERTS = 100
_DEFAULT_DELIVERY_MAX_ATTEMPTS = 3
_DEFAULT_DELIVERY_TIMEOUT_SECONDS = 2.0
_DEFAULT_IDEMPOTENCY_TTL_SECONDS = 900
_DEFAULT_LOG_LEVEL = "INFO"
_VALID_LOG_LEVELS = frozenset({"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"})


@dataclass(frozen=True, slots=True)
class GatewayConfig:
    """Runtime configuration with testable defaults and no credentials."""

    host: str = _DEFAULT_HOST
    port: int = _DEFAULT_PORT
    max_payload_bytes: int = _DEFAULT_MAX_PAYLOAD_BYTES
    max_alerts: int = _DEFAULT_MAX_ALERTS
    delivery_max_attempts: int = _DEFAULT_DELIVERY_MAX_ATTEMPTS
    delivery_timeout_seconds: float = _DEFAULT_DELIVERY_TIMEOUT_SECONDS
    idempotency_ttl_seconds: int = _DEFAULT_IDEMPOTENCY_TTL_SECONDS
    log_level: str = _DEFAULT_LOG_LEVEL

    # Secret file paths and values that must never be logged. Token contents
    # are read by adapters from these paths, never from this object.
    telegram_bot_token_file: Path | None = None
    telegram_chat_id: str | None = field(default=None, repr=False)
    telegram_api_base: str = "https://api.telegram.org"
    generic_webhook_url: str | None = field(default=None, repr=False)
    generic_webhook_token_file: Path | None = None
    webhook_bearer_token_file: Path | None = None

    def __post_init__(self) -> None:
        if not self.host:
            raise ValueError("host must not be empty")
        if not 1 <= self.port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if self.max_payload_bytes <= 0:
            raise ValueError("max_payload_bytes must be positive")
        if self.max_alerts <= 0:
            raise ValueError("max_alerts must be positive")
        if self.delivery_max_attempts <= 0:
            raise ValueError("delivery_max_attempts must be positive")
        if self.delivery_timeout_seconds <= 0:
            raise ValueError("delivery_timeout_seconds must be positive")
        if self.idempotency_ttl_seconds <= 0:
            raise ValueError("idempotency_ttl_seconds must be positive")
        if self.log_level not in _VALID_LOG_LEVELS:
            valid = ", ".join(sorted(_VALID_LOG_LEVELS))
            raise ValueError(f"log_level must be one of: {valid}")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> GatewayConfig:
        """Build configuration from an explicit environment mapping.

        ``.env`` files are never loaded here. Callers may pass a mapping in
        tests, or omit it to read the process environment.
        """

        source = os.environ if env is None else env
        return cls(
            host=source.get("NOTIFICATION_GATEWAY_HOST", _DEFAULT_HOST),
            port=_read_int(source, "NOTIFICATION_GATEWAY_PORT", _DEFAULT_PORT),
            max_payload_bytes=_read_int(
                source, "NOTIFICATION_GATEWAY_MAX_PAYLOAD_BYTES", _DEFAULT_MAX_PAYLOAD_BYTES
            ),
            max_alerts=_read_int(source, "NOTIFICATION_GATEWAY_MAX_ALERTS", _DEFAULT_MAX_ALERTS),
            delivery_max_attempts=_read_int(
                source,
                "NOTIFICATION_GATEWAY_DELIVERY_MAX_ATTEMPTS",
                _DEFAULT_DELIVERY_MAX_ATTEMPTS,
            ),
            delivery_timeout_seconds=_read_float(
                source,
                "NOTIFICATION_GATEWAY_DELIVERY_TIMEOUT_SECONDS",
                _DEFAULT_DELIVERY_TIMEOUT_SECONDS,
            ),
            idempotency_ttl_seconds=_read_int(
                source,
                "NOTIFICATION_GATEWAY_IDEMPOTENCY_TTL_SECONDS",
                _DEFAULT_IDEMPOTENCY_TTL_SECONDS,
            ),
            log_level=source.get("IOAP_LOG_LEVEL", _DEFAULT_LOG_LEVEL),
            telegram_bot_token_file=_read_optional_path(source, "TELEGRAM_BOT_TOKEN_FILE"),
            telegram_chat_id=_read_optional_str(source, "TELEGRAM_CHAT_ID"),
            telegram_api_base=_read_optional_str(source, "TELEGRAM_API_BASE_URL")
            or "https://api.telegram.org",
            generic_webhook_url=_read_optional_str(source, "SECONDARY_CHANNEL_ENDPOINT"),
            generic_webhook_token_file=_read_optional_path(
                source, "SECONDARY_CHANNEL_TOKEN_FILE"
            ),
            webhook_bearer_token_file=_read_optional_path(
                source, "ALERTMANAGER_WEBHOOK_TOKEN_FILE"
            ),
        )


def _read_int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer") from exc


def _read_float(env: Mapping[str, str], key: str, default: float) -> float:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be a number") from exc


def _read_optional_path(env: Mapping[str, str], key: str) -> Path | None:
    raw = env.get(key)
    if raw is None or not raw.strip():
        return None
    return Path(raw.strip())


def _read_optional_str(env: Mapping[str, str], key: str) -> str | None:
    raw = env.get(key)
    if raw is None or not raw.strip():
        return None
    return raw.strip()
