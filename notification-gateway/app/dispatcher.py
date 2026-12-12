"""Dispatch normalized events to notification channels.

The dispatcher is intentionally separate from the HTTP layer. It coordinates
per-channel delivery, in-memory idempotency and bounded concurrency. Adapters
own their own retry/timeout behaviour; the dispatcher does not retry.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.adapters.base import BaseAdapter, DeliveryResult
from app.normalize import NormalizedEvent


class DispatcherUnavailableError(Exception):
    """Raised when the dispatcher cannot accept work."""


@dataclass(slots=True)
class _ChannelEntry:
    status: str  # "in_flight" | "success" | "failed"
    created_at: float
    event: asyncio.Event = field(default_factory=asyncio.Event)
    result: DeliveryResult | None = None


class IdempotencyStore:
    """In-memory per-event/per-channel idempotency store.

    States:
    - missing: channel has not succeeded; delivery may run.
    - in_flight: a delivery is currently running; callers wait for it.
    - success: delivery completed successfully; callers receive the cached
      successful result.
    - failed: delivery finished unsuccessfully; current waiters receive the
      result but the entry is removed so future requests can retry.

    Failed deliveries are not cached as successes. Successful deliveries are
    kept until TTL expiry or capacity eviction.
    """

    def __init__(
        self,
        *,
        ttl_seconds: int = 900,
        max_entries: int = 1024,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock if clock is not None else time.monotonic
        self._lock = asyncio.Lock()
        self._entries: dict[tuple[str, str], _ChannelEntry] = {}

    @property
    def ttl_seconds(self) -> int:
        return self._ttl_seconds

    @property
    def max_entries(self) -> int:
        return self._max_entries

    async def size(self) -> int:
        async with self._lock:
            self._purge_expired(self._clock())
            return len(self._entries)

    async def execute(
        self,
        event_id: str,
        channel: str,
        send: Callable[[], Awaitable[DeliveryResult]],
    ) -> tuple[DeliveryResult, bool]:
        """Run ``send`` unless this event/channel already succeeded.

        Returns ``(result, duplicate)`` where ``duplicate`` is True when a
        previous completed delivery result was reused.
        """

        while True:
            async with self._lock:
                now = self._clock()
                self._purge_expired(now)
                key = (event_id, channel)
                entry = self._entries.get(key)

                if entry is not None and entry.status == "success":
                    if entry.result is None:
                        # Should not happen; treat as missing.
                        del self._entries[key]
                    else:
                        return entry.result, True

                if entry is not None and entry.status == "in_flight":
                    waiter = entry
                    should_wait = True
                else:
                    self._ensure_capacity(now)
                    entry = _ChannelEntry(status="in_flight", created_at=now)
                    self._entries[key] = entry
                    waiter = entry
                    should_wait = False

            if should_wait:
                await waiter.event.wait()
                # Use the entry object directly: failures are removed from the dict
                # before waking waiters so future requests can retry.
                if waiter.result is not None and waiter.status in {"success", "failed"}:
                    return waiter.result, True
                continue

            try:
                result = await send()
            except Exception:
                # Defensive: adapters should return DeliveryResult, but never let an
                # unexpected exception leak credentials or break sibling channels.
                result = DeliveryResult(
                    success=False,
                    channel=channel,
                    attempt=1,
                    latency_ms=0.0,
                    error_class="internal_error",
                    retryable=False,
                )

            async with self._lock:
                current = self._entries.get(key)
                if current is entry:
                    entry.result = result
                    if result.success:
                        entry.status = "success"
                        entry.created_at = self._clock()
                    else:
                        # Wake concurrent waiters with the failed result, then remove
                        # the entry so a future request can retry this channel.
                        entry.status = "failed"
                        del self._entries[key]
                    entry.event.set()
            return result, False

    def _purge_expired(self, now: float) -> None:
        expired = [
            key
            for key, entry in self._entries.items()
            if entry.status == "success" and now - entry.created_at >= self._ttl_seconds
        ]
        for key in expired:
            self._entries.pop(key, None)

    def _ensure_capacity(self, now: float) -> None:
        self._purge_expired(now)
        while len(self._entries) >= self._max_entries:
            # Evict oldest non-in-flight success entry first.
            victim_key = None
            victim_age = -1.0
            for key, entry in self._entries.items():
                if entry.status != "success":
                    continue
                age = now - entry.created_at
                if age > victim_age:
                    victim_key = key
                    victim_age = age
            if victim_key is None:
                # All entries are in-flight; refuse to create an unbounded entry.
                raise DispatcherUnavailableError("idempotency cache is full")
            del self._entries[victim_key]


@dataclass(frozen=True, slots=True)
class DispatchResult:
    """Aggregate result for one event across all channels."""

    event_id: str
    alertname: str
    status: str
    results: tuple[DeliveryResult, ...]
    duplicates: dict[str, bool]

    @property
    def success(self) -> bool:
        return bool(self.results) and all(result.success for result in self.results)

    @property
    def failed_channels(self) -> tuple[str, ...]:
        return tuple(result.channel for result in self.results if not result.success)

    @property
    def successful_channels(self) -> tuple[str, ...]:
        return tuple(result.channel for result in self.results if result.success)

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "alertname": self.alertname,
            "status": self.status,
            "delivered": self.success,
            "channels": {
                result.channel: {
                    "success": result.success,
                    "duplicate": self.duplicates.get(result.channel, False),
                    "attempts": result.attempt,
                    "http_status": result.http_status,
                    "error_class": result.error_class,
                    "retryable": result.retryable,
                }
                for result in self.results
            },
        }


class NotificationDispatcher:
    """Fan out a normalized event to configured adapters."""

    def __init__(
        self,
        adapters: list[BaseAdapter],
        *,
        idempotency: IdempotencyStore,
        max_concurrency: int = 4,
    ) -> None:
        if max_concurrency <= 0:
            raise ValueError("max_concurrency must be positive")
        self._adapters = list(adapters)
        self._idempotency = idempotency
        self._semaphore = asyncio.Semaphore(max_concurrency)

    @property
    def adapters(self) -> tuple[BaseAdapter, ...]:
        return tuple(self._adapters)

    async def dispatch(self, event: NormalizedEvent) -> DispatchResult:
        if not self._adapters:
            raise DispatcherUnavailableError("no delivery adapters are configured")

        tasks = [self._dispatch_one(adapter, event) for adapter in self._adapters]
        pairs = await asyncio.gather(*tasks)
        results = tuple(result for result, _ in pairs)
        duplicates = {result.channel: duplicate for result, duplicate in pairs}
        return DispatchResult(
            event_id=event.event_id,
            alertname=event.alertname,
            status=event.status,
            results=results,
            duplicates=duplicates,
        )

    async def _dispatch_one(
        self, adapter: BaseAdapter, event: NormalizedEvent
    ) -> tuple[DeliveryResult, bool]:
        async def send() -> DeliveryResult:
            async with self._semaphore:
                return await asyncio.to_thread(adapter.send, event)

        return await self._idempotency.execute(event.event_id, adapter.channel, send)
