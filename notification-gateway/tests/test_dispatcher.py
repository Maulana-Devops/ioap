"""Dispatcher and idempotency tests."""

from __future__ import annotations

import asyncio
import threading

from app.adapters.base import DeliveryResult
from app.dispatcher import IdempotencyStore, NotificationDispatcher
from app.normalize import NormalizedEvent


class _Adapter:
    def __init__(self, channel: str, *, success: bool = True, delay: float = 0.0):
        self.channel = channel
        self.success = success
        self.delay = delay
        self.calls = 0
        self.lock = threading.Lock()

    def send(self, event):
        with self.lock:
            self.calls += 1
        if self.delay:
            import time

            time.sleep(self.delay)
        return DeliveryResult(
            success=self.success,
            channel=self.channel,
            attempt=1,
            latency_ms=1.0,
            http_status=200 if self.success else 500,
            error_class=None if self.success else "http_error",
            retryable=not self.success,
        )


class _ExplodingAdapter:
    channel = "boom"

    def __init__(self):
        self.calls = 0

    def send(self, event):
        self.calls += 1
        raise RuntimeError("boom")


def _event(*, event_id="e1", status="firing", alertname="HighCpu"):
    return NormalizedEvent(
        event_id=event_id,
        alertname=alertname,
        severity="warning",
        instance="n1",
        status=status,
        summary="s",
        description="d",
        starts_at="2026-01-01T00:00:00Z",
        ends_at="0001-01-01T00:00:00Z",
        alert_count=1,
        fingerprints=("fp1",),
    )


def test_dispatch_sends_to_both_channels():
    tg = _Adapter("telegram")
    wh = _Adapter("webhook")
    dispatcher = NotificationDispatcher([tg, wh], idempotency=IdempotencyStore())
    result = asyncio.run(dispatcher.dispatch(_event()))
    assert result.success is True
    assert tg.calls == 1
    assert wh.calls == 1
    assert set(result.successful_channels) == {"telegram", "webhook"}


def test_dispatch_both_fail():
    tg = _Adapter("telegram", success=False)
    wh = _Adapter("webhook", success=False)
    dispatcher = NotificationDispatcher([tg, wh], idempotency=IdempotencyStore())
    result = asyncio.run(dispatcher.dispatch(_event()))
    assert result.success is False
    assert set(result.failed_channels) == {"telegram", "webhook"}


def test_dispatch_partial_failure_telegram_fails():
    tg = _Adapter("telegram", success=False)
    wh = _Adapter("webhook", success=True)
    dispatcher = NotificationDispatcher([tg, wh], idempotency=IdempotencyStore())
    result = asyncio.run(dispatcher.dispatch(_event()))
    assert result.success is False
    assert result.failed_channels == ("telegram",)
    assert result.successful_channels == ("webhook",)
    assert tg.calls == 1
    assert wh.calls == 1


def test_dispatch_partial_failure_webhook_fails():
    tg = _Adapter("telegram", success=True)
    wh = _Adapter("webhook", success=False)
    dispatcher = NotificationDispatcher([tg, wh], idempotency=IdempotencyStore())
    result = asyncio.run(dispatcher.dispatch(_event()))
    assert result.success is False
    assert result.failed_channels == ("webhook",)
    assert result.successful_channels == ("telegram",)


def test_one_channel_error_does_not_block_other():
    class _Bad:
        channel = "telegram"

        def __init__(self):
            self.calls = 0

        def send(self, event):
            self.calls += 1
            raise RuntimeError("boom")

    bad = _Bad()
    wh = _Adapter("webhook", success=True)
    dispatcher = NotificationDispatcher([bad, wh], idempotency=IdempotencyStore())
    result = asyncio.run(dispatcher.dispatch(_event()))

    assert result.success is False
    assert bad.calls == 1
    assert wh.calls == 1
    assert result.failed_channels == ("telegram",)
    assert result.successful_channels == ("webhook",)


def test_successful_channel_not_resent_on_retry_after_partial_failure():
    tg = _Adapter("telegram", success=False)
    wh = _Adapter("webhook", success=True)
    dispatcher = NotificationDispatcher([tg, wh], idempotency=IdempotencyStore())
    event = _event(event_id="same")

    first = asyncio.run(dispatcher.dispatch(event))
    assert first.success is False
    assert tg.calls == 1
    assert wh.calls == 1

    # Fix telegram for retry; webhook should not be called again.
    tg.success = True
    second = asyncio.run(dispatcher.dispatch(event))
    assert second.success is True
    assert tg.calls == 2
    assert wh.calls == 1
    assert second.duplicates["webhook"] is True
    assert second.duplicates["telegram"] is False


def test_failed_channel_can_retry():
    tg = _Adapter("telegram", success=False)
    dispatcher = NotificationDispatcher([tg], idempotency=IdempotencyStore())
    event = _event(event_id="retry")
    first = asyncio.run(dispatcher.dispatch(event))
    second = asyncio.run(dispatcher.dispatch(event))
    assert first.success is False
    assert second.success is False
    assert tg.calls == 2


def test_firing_and_resolved_do_not_collide():
    tg = _Adapter("telegram", success=True)
    dispatcher = NotificationDispatcher([tg], idempotency=IdempotencyStore())
    firing = _event(event_id="fire1", status="firing")
    resolved = _event(event_id="resolve1", status="resolved")
    asyncio.run(dispatcher.dispatch(firing))
    asyncio.run(dispatcher.dispatch(resolved))
    assert tg.calls == 2


def test_idempotency_ttl_expires():
    clock = {"now": 100.0}
    store = IdempotencyStore(ttl_seconds=10, clock=lambda: clock["now"])
    tg = _Adapter("telegram", success=True)
    dispatcher = NotificationDispatcher([tg], idempotency=store)
    event = _event(event_id="ttl")

    asyncio.run(dispatcher.dispatch(event))
    asyncio.run(dispatcher.dispatch(event))
    assert tg.calls == 1

    clock["now"] = 111.0
    asyncio.run(dispatcher.dispatch(event))
    assert tg.calls == 2


def test_idempotency_capacity_limit_evicts_old_success():
    clock = {"now": 100.0}
    store = IdempotencyStore(ttl_seconds=1000, max_entries=1, clock=lambda: clock["now"])
    tg = _Adapter("telegram", success=True)
    dispatcher = NotificationDispatcher([tg], idempotency=store)

    asyncio.run(dispatcher.dispatch(_event(event_id="e1")))
    clock["now"] = 101.0
    asyncio.run(dispatcher.dispatch(_event(event_id="e2")))
    # e1 was evicted (max_entries=1), so sending e1 again should call adapter.
    clock["now"] = 102.0
    asyncio.run(dispatcher.dispatch(_event(event_id="e1")))
    assert tg.calls == 3


def test_concurrent_duplicate_request_does_not_double_send():
    tg = _Adapter("telegram", success=True, delay=0.05)
    dispatcher = NotificationDispatcher([tg], idempotency=IdempotencyStore())
    event = _event(event_id="concurrent")

    async def run():
        return await asyncio.gather(dispatcher.dispatch(event), dispatcher.dispatch(event))

    r1, r2 = asyncio.run(run())
    assert tg.calls == 1
    assert r1.success is True
    assert r2.success is True
    # one caller was duplicate waiter
    assert (r1.duplicates["telegram"] or r2.duplicates["telegram"]) is True


def test_cache_not_marked_success_before_delivery_completes():
    started = threading.Event()
    release = threading.Event()

    class _BlockingAdapter:
        channel = "telegram"

        def __init__(self):
            self.calls = 0

        def send(self, event):
            self.calls += 1
            started.set()
            release.wait(timeout=2)
            return DeliveryResult(
                success=True,
                channel="telegram",
                attempt=1,
                latency_ms=1.0,
                http_status=200,
            )

    adapter = _BlockingAdapter()
    dispatcher = NotificationDispatcher([adapter], idempotency=IdempotencyStore())
    event = _event(event_id="blocking")

    async def run():
        task1 = asyncio.create_task(dispatcher.dispatch(event))
        await asyncio.to_thread(started.wait, 2)
        # second request arrives while first is in-flight
        task2 = asyncio.create_task(dispatcher.dispatch(event))
        await asyncio.sleep(0.05)
        assert adapter.calls == 1
        release.set()
        return await asyncio.gather(task1, task2)

    r1, r2 = asyncio.run(run())
    assert adapter.calls == 1
    assert r1.success is True and r2.success is True
