"""Structured JSON logging and credential redaction for the gateway.

Adapters only ever log an allowlisted set of delivery fields. Anything that
could carry a credential (tokens, chat IDs, Authorization headers, full URLs and
raw request/response bodies) is intentionally absent from the log record.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import IO, Any

LOGGER_NAME = "ioap.gateway"
ADAPTER_LOGGER_NAME = "ioap.gateway.adapters"

# Fields that delivery logs are allowed to contain.
ALLOWED_DELIVERY_FIELDS = frozenset(
    {
        "event_id",
        "alertname",
        "status",
        "channel",
        "attempt",
        "outcome",
        "http_status",
        "latency_ms",
        "error_class",
    }
)

_TELEGRAM_BOT_URL_RE = re.compile(
    r"(https?://api\.telegram\.org/bot)[^\s\"'<>]+", re.IGNORECASE
)
_BEARER_RE = re.compile(r"\b(bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_QUERY_RE = re.compile(r"\?[^\s\"'<>]*")

_REDACTED = "***"


def sanitize_text(value: object, *, secrets: Iterable[str] = ()) -> str:
    """Remove known secrets and sensitive URL fragments from arbitrary text."""

    text = str(value)
    for secret in secrets:
        if secret:
            text = text.replace(secret, _REDACTED)
    text = _TELEGRAM_BOT_URL_RE.sub(rf"\1{_REDACTED}", text)
    text = _BEARER_RE.sub(rf"\1{_REDACTED}", text)
    text = _QUERY_RE.sub(f"?{_REDACTED}", text)
    return text


def sanitize_exception(exc: BaseException, *, secrets: Iterable[str] = ()) -> str:
    """Render an exception as a sanitized, credential-free string."""

    return f"{type(exc).__name__}: {sanitize_text(str(exc), secrets=secrets)}"


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per log record."""

    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "ioap_fields", None)
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
        }
        if isinstance(fields, dict):
            for key, value in fields.items():
                if key in ALLOWED_DELIVERY_FIELDS:
                    payload[key] = sanitize_text(value) if isinstance(value, str) else value
        else:
            payload["message"] = sanitize_text(record.getMessage())
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO", stream: IO[str] | None = None) -> logging.Logger:
    """Configure the gateway logger and quiet noisy HTTP client loggers."""

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level.upper())
    logger.propagate = False

    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)

    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    return logger


def get_logger(name: str = ADAPTER_LOGGER_NAME) -> logging.Logger:
    """Return a child logger that propagates to the gateway logger."""

    return logging.getLogger(name)


def log_delivery_attempt(
    *,
    event_id: str,
    alertname: str,
    status: str,
    channel: str,
    attempt: int,
    outcome: str,
    latency_ms: float,
    http_status: int | None = None,
    error_class: str | None = None,
    logger: logging.Logger | None = None,
) -> None:
    """Write one allowlisted delivery log record."""

    fields: dict[str, Any] = {
        "event_id": event_id,
        "alertname": alertname,
        "status": status,
        "channel": channel,
        "attempt": attempt,
        "outcome": outcome,
        "http_status": http_status,
        "latency_ms": round(latency_ms, 2),
        "error_class": error_class,
    }
    target = logger if logger is not None else get_logger()
    target.info("delivery", extra={"ioap_fields": fields})
