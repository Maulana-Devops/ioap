"""Telegram ``sendMessage`` delivery adapter.

The bot token is read from a secret file and placed only in the request URL
path. That URL is never logged, wrapped in an exception or returned in a
:class:`DeliveryResult`.
"""

from __future__ import annotations

import html
import logging
import re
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

TELEGRAM_API_BASE = "https://api.telegram.org"
MAX_MESSAGE_LENGTH = 4096
FIRING_ICON = "\U0001f525"
RESOLVED_ICON = "\u2705"
_TAG_RE = re.compile(r"</?(?:b|code)>")
# Reserved characters so balancing tags after truncation cannot exceed the limit.
_TAG_CLOSE_RESERVE = 16


class TelegramAdapter(BaseAdapter):
    """Send one normalized event to a Telegram chat."""

    channel = "telegram"

    def __init__(
        self,
        *,
        token_file: Path | None,
        chat_id: str | None,
        client: httpx.Client | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        logger: logging.Logger | None = None,
        api_base: str = TELEGRAM_API_BASE,
    ) -> None:
        super().__init__(
            client=client,
            retry_policy=retry_policy,
            sleep=sleep,
            clock=clock,
            logger=logger,
        )
        self._token_file = token_file
        self._chat_id = chat_id
        self._api_base = api_base.rstrip("/")
        self._cached_token: str | None = None

    def _get_token(self) -> str:
        if self._cached_token is None:
            self._cached_token = read_secret_file(
                self._token_file, label="telegram bot token"
            )
        return self._cached_token

    def _send_once(self, event: NormalizedEvent) -> httpx.Response:
        token = self._get_token()
        if not self._chat_id:
            raise AdapterConfigurationError("telegram chat id is not configured")

        url = f"{self._api_base}/bot{token}/sendMessage"
        payload = {
            "chat_id": self._chat_id,
            "text": format_telegram_message(event),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        return self._client.post(
            url,
            json=payload,
            timeout=self.retry_policy.timeout_seconds,
        )


def format_telegram_message(event: NormalizedEvent) -> str:
    """Render a normalized event as HTML-safe Telegram text."""

    icon = FIRING_ICON if event.status == "firing" else RESOLVED_ICON
    lines = [
        f"{icon} <b>{html.escape(event.alertname, quote=False)}</b>"
        f" \u2014 {html.escape(event.status.upper(), quote=False)}",
    ]
    if event.severity:
        lines.append(f"<b>Severity:</b> {html.escape(event.severity, quote=False)}")
    if event.instance:
        lines.append(f"<b>Instance:</b> {html.escape(event.instance, quote=False)}")
    if event.summary:
        lines.append(f"<b>Summary:</b> {html.escape(event.summary, quote=False)}")
    if event.description:
        lines.append(f"<b>Description:</b> {html.escape(event.description, quote=False)}")
    lines.append(f"<b>Alerts:</b> {event.alert_count}")
    lines.append(f"<b>Event:</b> <code>{html.escape(event.event_id, quote=False)}</code>")

    return _truncate_html("\n".join(lines), MAX_MESSAGE_LENGTH)


def _truncate_html(text: str, limit: int) -> str:
    """Truncate HTML text without cutting an entity or an opening tag in half."""

    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text

    budget = max(limit - _TAG_CLOSE_RESERVE, 0)
    cut = text[:budget]
    last_open_tag = cut.rfind("<")
    last_close_tag = cut.rfind(">")
    if last_open_tag > last_close_tag:
        cut = cut[:last_open_tag]

    last_ampersand = cut.rfind("&")
    last_semicolon = cut.rfind(";")
    if last_ampersand > last_semicolon and len(cut) - last_ampersand <= 10:
        cut = cut[:last_ampersand]

    return _balance_tags(cut) + "\u2026"


def _balance_tags(text: str) -> str:
    stack: list[str] = []
    for match in _TAG_RE.finditer(text):
        tag = match.group(0)
        if tag.startswith("</"):
            if stack and stack[-1] == tag[2:-1]:
                stack.pop()
        else:
            stack.append(tag[1:-1])
    return text + "".join(f"</{tag}>" for tag in reversed(stack))
