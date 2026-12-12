"""Shared delivery contract and bounded retry engine for adapters."""

from __future__ import annotations

import logging
import math
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.normalize import NormalizedEvent
from app.observability import get_logger, log_delivery_attempt

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_TIMEOUT_SECONDS = 2.0
DEFAULT_BACKOFF_SECONDS: tuple[float, ...] = (0.5, 1.0)
DEFAULT_MAX_TOTAL_BACKOFF_SECONDS = 3.0
DEFAULT_MAX_RETRY_AFTER_SECONDS = 2.0


class AdapterConfigurationError(Exception):
    """A local configuration problem that cannot be fixed by retrying.

    Messages raised with this error must never contain credentials or secret
    file contents.
    """


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """Outcome of one adapter delivery.

    The result deliberately holds no credentials, headers, URLs or response
    bodies so it is safe to log and return from the future dispatcher.
    """

    success: bool
    channel: str
    attempt: int
    latency_ms: float
    http_status: int | None = None
    error_class: str | None = None
    retryable: bool = False


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Bounded retry configuration."""

    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    backoff_seconds: tuple[float, ...] = DEFAULT_BACKOFF_SECONDS
    max_total_backoff_seconds: float = DEFAULT_MAX_TOTAL_BACKOFF_SECONDS
    max_retry_after_seconds: float = DEFAULT_MAX_RETRY_AFTER_SECONDS

    def __post_init__(self) -> None:
        if self.max_attempts <= 0:
            raise ValueError("max_attempts must be positive")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if any(delay < 0 for delay in self.backoff_seconds):
            raise ValueError("backoff_seconds must not be negative")
        if self.max_total_backoff_seconds < 0:
            raise ValueError("max_total_backoff_seconds must not be negative")
        if self.max_retry_after_seconds <= 0:
            raise ValueError("max_retry_after_seconds must be positive")

    def delay_for(self, failed_attempt: int, retry_after: float | None) -> float:
        """Return the wait before the next attempt.

        ``failed_attempt`` is the 1-based attempt that just failed. An explicit
        ``retry_after`` (for example from HTTP 429) is clamped to the policy
        maximum so a server cannot extend retries without bound.
        """

        if retry_after is not None:
            return min(max(retry_after, 0.0), self.max_retry_after_seconds)
        return self._base_backoff(failed_attempt)

    def _base_backoff(self, failed_attempt: int) -> float:
        if not self.backoff_seconds:
            return 0.0
        index = max(failed_attempt - 1, 0)
        if index >= len(self.backoff_seconds):
            return self.backoff_seconds[-1]
        return self.backoff_seconds[index]


class BaseAdapter(ABC):
    """Common retry, timing and logging behaviour for delivery adapters."""

    channel: str

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._owns_client = client is None
        self._client = client if client is not None else httpx.Client()
        self.retry_policy = retry_policy if retry_policy is not None else RetryPolicy()
        self._sleep = sleep if sleep is not None else time.sleep
        self._clock = clock if clock is not None else time.monotonic
        self._logger = logger if logger is not None else get_logger()

        # Defense in depth: httpx logs full request URLs (including the Telegram
        # bot token path) at INFO/DEBUG, so keep client loggers at WARNING.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)

    def close(self) -> None:
        """Close the HTTP client if this adapter created it."""

        if self._owns_client:
            self._client.close()

    def send(self, event: NormalizedEvent) -> DeliveryResult:
        """Deliver an event, retrying transient failures within the policy."""

        total_wait = 0.0
        attempt = 1
        while True:
            started = self._clock()
            http_status: int | None = None
            error_class: str | None = None
            retryable = False
            retry_after: float | None = None

            try:
                response = self._send_once(event)
                http_status = response.status_code
                if 200 <= http_status < 300:
                    return self._finalize(
                        event,
                        attempt,
                        started,
                        success=True,
                        http_status=http_status,
                        error_class=None,
                        retryable=False,
                        outcome="success",
                    )
                retryable = http_status == 429 or 500 <= http_status <= 599
                error_class = "http_error"
                if retryable:
                    retry_after = self._extract_retry_after(response)
            except AdapterConfigurationError:
                return self._finalize(
                    event,
                    attempt,
                    started,
                    success=False,
                    http_status=None,
                    error_class="config_error",
                    retryable=False,
                    outcome="failure",
                )
            except httpx.TimeoutException:
                error_class = "timeout"
                retryable = True
            except httpx.TransportError:
                error_class = "network_error"
                retryable = True
            except Exception:  # noqa: BLE001 - sanitized, non-retryable catch-all
                error_class = "internal_error"
                retryable = False

            if not retryable or attempt >= self.retry_policy.max_attempts:
                return self._finalize(
                    event,
                    attempt,
                    started,
                    success=False,
                    http_status=http_status,
                    error_class=error_class,
                    retryable=retryable,
                    outcome="failure",
                )

            delay = self.retry_policy.delay_for(attempt, retry_after)
            if total_wait + delay > self.retry_policy.max_total_backoff_seconds:
                return self._finalize(
                    event,
                    attempt,
                    started,
                    success=False,
                    http_status=http_status,
                    error_class=error_class,
                    retryable=retryable,
                    outcome="failure",
                )

            self._log(
                event,
                attempt,
                self._elapsed_ms(started),
                http_status,
                error_class,
                "retry",
            )
            if delay > 0:
                self._sleep(delay)
                total_wait += delay
            attempt += 1

    @abstractmethod
    def _send_once(self, event: NormalizedEvent) -> httpx.Response:
        """Perform a single delivery attempt.

        Implementations may raise :class:`AdapterConfigurationError` for local
        configuration problems and ``httpx`` transport errors for network
        failures.
        """

    def _finalize(
        self,
        event: NormalizedEvent,
        attempt: int,
        started: float,
        *,
        success: bool,
        http_status: int | None,
        error_class: str | None,
        retryable: bool,
        outcome: str,
    ) -> DeliveryResult:
        latency_ms = self._elapsed_ms(started)
        result = DeliveryResult(
            success=success,
            channel=self.channel,
            attempt=attempt,
            latency_ms=latency_ms,
            http_status=http_status,
            error_class=error_class,
            retryable=retryable,
        )
        self._log(event, attempt, latency_ms, http_status, error_class, outcome)
        return result

    def _elapsed_ms(self, started: float) -> float:
        return max((self._clock() - started) * 1000.0, 0.0)

    def _log(
        self,
        event: NormalizedEvent,
        attempt: int,
        latency_ms: float,
        http_status: int | None,
        error_class: str | None,
        outcome: str,
    ) -> None:
        log_delivery_attempt(
            event_id=event.event_id,
            alertname=event.alertname,
            status=event.status,
            channel=self.channel,
            attempt=attempt,
            outcome=outcome,
            latency_ms=latency_ms,
            http_status=http_status,
            error_class=error_class,
            logger=self._logger,
        )

    @staticmethod
    def _extract_retry_after(response: httpx.Response) -> float | None:
        header = response.headers.get("Retry-After")
        value = _parse_positive_float(header)
        if value is not None:
            return value

        try:
            data = response.json()
        except Exception:  # noqa: BLE001 - malformed or empty body is not fatal
            return None
        if isinstance(data, dict):
            parameters = data.get("parameters")
            if isinstance(parameters, dict):
                return _parse_positive_float(parameters.get("retry_after"))
        return None


def read_secret_file(path: Path | None, *, label: str) -> str:
    """Read a secret from a file without ever exposing its contents.

    Raises :class:`AdapterConfigurationError` with a credential-free message so
    a missing or unreadable file is treated as a non-retryable configuration
    problem.
    """

    if path is None:
        raise AdapterConfigurationError(f"{label} is not configured")
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        raise AdapterConfigurationError(f"{label} could not be read") from None
    if not value:
        raise AdapterConfigurationError(f"{label} is empty")
    return value


def _parse_positive_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed < 0:
        return None
    return parsed
