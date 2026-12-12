"""API tests for the FastAPI gateway surface."""

from __future__ import annotations

from app.adapters.base import DeliveryResult
from app.config import GatewayConfig
from app.dispatcher import IdempotencyStore, NotificationDispatcher
from app.main import create_app
from app.security import BearerTokenAuth
from fastapi.testclient import TestClient


class _DummyAdapter:
    def __init__(self, channel: str, *, success: bool = True) -> None:
        self.channel = channel
        self.success = success
        self.calls = 0

    def send(self, event):
        self.calls += 1
        return DeliveryResult(
            success=self.success,
            channel=self.channel,
            attempt=1,
            latency_ms=1.0,
            http_status=200 if self.success else 500,
            error_class=None if self.success else "http_error",
            retryable=not self.success,
        )


def _payload(*, alert_count: int = 1):
    alerts = []
    for i in range(alert_count):
        alerts.append(
            {
                "status": "firing",
                "labels": {"alertname": "HighCpu", "severity": "warning", "instance": f"n{i}"},
                "annotations": {"summary": "s", "description": "d"},
                "startsAt": "2026-01-01T00:00:00Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "http://prom.local",
                "fingerprint": f"fp{i}",
            }
        )
    return {
        "version": "4",
        "groupKey": "g1",
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "gw",
        "groupLabels": {"alertname": "HighCpu"},
        "commonLabels": {"alertname": "HighCpu", "severity": "warning", "instance": "n0"},
        "commonAnnotations": {"summary": "s", "description": "d"},
        "externalURL": "http://alertmanager.local",
        "alerts": alerts,
    }


def _app(
    tmp_path,
    *,
    adapters=None,
    max_payload_bytes=1024 * 1024,
    max_alerts=100,
    token="DUMMY-BEARER-TOKEN",
    auth_file=None,
):
    token_path = tmp_path / "bearer_token"
    token_path.write_text(token, encoding="utf-8")
    auth = BearerTokenAuth(token_file=auth_file or token_path)
    config = GatewayConfig(
        webhook_bearer_token_file=auth_file or token_path,
        telegram_bot_token_file=tmp_path / "telegram_token",
        telegram_chat_id="123",
        generic_webhook_url="https://example.invalid/webhook",
        max_payload_bytes=max_payload_bytes,
        max_alerts=max_alerts,
    )
    adps = (
        adapters
        if adapters is not None
        else [_DummyAdapter("telegram"), _DummyAdapter("webhook")]
    )
    dispatcher = NotificationDispatcher(adps, idempotency=IdempotencyStore())
    app = create_app(config=config, dispatcher=dispatcher, auth=auth)
    # readiness is set in lifespan based on adapters+auth; tests use real lifespan
    return app


def test_healthz_ok(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_readyz_ok_when_config_valid(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready"}


def test_readyz_fails_when_auth_secret_missing(tmp_path):
    missing = tmp_path / "missing"
    token_path = tmp_path / "bearer_token"
    token_path.write_text("DUMMY-BEARER-TOKEN", encoding="utf-8")
    config = GatewayConfig(
        webhook_bearer_token_file=missing,
        telegram_bot_token_file=tmp_path / "telegram_token",
        telegram_chat_id="123",
        generic_webhook_url="https://example.invalid/webhook",
    )
    dispatcher = NotificationDispatcher([_DummyAdapter("telegram")], idempotency=IdempotencyStore())
    app = create_app(config=config, dispatcher=dispatcher, auth=BearerTokenAuth(token_file=missing))
    with TestClient(app) as client:
        resp = client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json() == {"status": "not_ready"}


def test_post_missing_bearer_token_rejected(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post("/webhook/alertmanager", json=_payload())
    assert resp.status_code == 401


def test_post_wrong_bearer_token_rejected(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            json=_payload(),
            headers={"Authorization": "Bearer wrong"},
        )
    assert resp.status_code == 401


def test_post_valid_token_accepted(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            json=_payload(),
            headers={"Authorization": "Bearer DUMMY-BEARER-TOKEN"},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["delivered"] is True
    assert set(body["channels"].keys()) == {"telegram", "webhook"}


def test_post_invalid_payload_rejected(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            json={"bad": "payload"},
            headers={
                "Authorization": "Bearer DUMMY-BEARER-TOKEN",
                "Content-Type": "application/json",
            },
        )
    assert resp.status_code == 400
    assert resp.json() == {"detail": "invalid payload"}


def test_post_invalid_json_rejected(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            content=b"{not json",
            headers={
                "Authorization": "Bearer DUMMY-BEARER-TOKEN",
                "Content-Type": "application/json",
            },
        )
    assert resp.status_code == 400
    assert resp.json() == {"detail": "invalid json"}


def test_post_oversized_body_rejected(tmp_path):
    app = _app(tmp_path, max_payload_bytes=100)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            content=b"{" + b"a" * 200 + b"}",
            headers={
                "Authorization": "Bearer DUMMY-BEARER-TOKEN",
                "Content-Type": "application/json",
            },
        )
    assert resp.status_code == 413


def test_post_wrong_media_type_rejected(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            content=b"{}",
            headers={"Authorization": "Bearer DUMMY-BEARER-TOKEN", "Content-Type": "text/plain"},
        )
    assert resp.status_code == 415


def test_post_too_many_alerts_rejected(tmp_path):
    app = _app(tmp_path, max_alerts=2)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            json=_payload(alert_count=3),
            headers={"Authorization": "Bearer DUMMY-BEARER-TOKEN"},
        )
    assert resp.status_code == 400
    assert resp.json() == {"detail": "too many alerts"}
