"""Generic webhook delivery adapter.

Sends the normalized IOAP event (never the raw Alertmanager payload) as stable
JSON. The endpoint URL and optional bearer token are never logged.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

import httpx

from app.adapters.base import (
    AdapterConfigurationError,
    BaseAdapter,
    RetryPolicy,
    read_secret_file,
)
from app.normalize import NormalizedEvent

WEBHOOK_SCHEMA_VERSION = "ioap.notification.v1"


class WebhookAdapter(BaseAdapter):
    """Send one normalized event to a generic HTTP endpoint."""

    channel = "webhook"

    def __init__(
        self,
        *,
        url: str | None,
        token_file: Path | None = None,
        client: httpx.Client | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(
            client=client,
            retry_policy=retry_policy,
            sleep=sleep,
            clock=clock,
            logger=logger,
        )
        self._url = url
        self._token_file = token_file

    def _send_once(self, event: NormalizedEvent) -> httpx.Response:
        if not self._url:
            raise AdapterConfigurationError("webhook url is not configured")
        if not self._url.lower().startswith(("http://", "https://")):
            raise AdapterConfigurationError("webhook url is invalid")

        headers = {"Accept": "application/json"}
        if self._token_file is not None:
            token = read_secret_file(self._token_file, label="webhook token")
            headers["Authorization"] = f"Bearer {token}"

        return self._client.post(
            self._url,
            json=build_webhook_payload(event),
            headers=headers,
            timeout=self.retry_policy.timeout_seconds,
        )


def build_webhook_payload(event: NormalizedEvent) -> dict[str, object]:
    """Return the stable JSON representation of a normalized event."""

    return {
        "schema": WEBHOOK_SCHEMA_VERSION,
        "event_id": event.event_id,
        "alertname": event.alertname,
        "severity": event.severity,
        "instance": event.instance,
        "status": event.status,
        "summary": event.summary,
        "description": event.description,
        "starts_at": event.starts_at.isoformat(),
        "ends_at": event.ends_at.isoformat(),
        "alert_count": event.alert_count,
        "fingerprints": list(event.fingerprints),
    }
