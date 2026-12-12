"""Security and authentication tests."""

from __future__ import annotations

import io

from app.adapters.base import DeliveryResult
from app.config import GatewayConfig
from app.dispatcher import IdempotencyStore, NotificationDispatcher
from app.main import create_app
from app.observability import configure_logging
from fastapi.testclient import TestClient


class _DummyAdapter:
    channel = "dummy"

    def __init__(self) -> None:
        self.calls = 0

    def send(self, event):  # pragma: no cover - should not be called on auth failures
        self.calls += 1
        return DeliveryResult(
            success=True,
            channel=self.channel,
            attempt=1,
            latency_ms=1.0,
            http_status=200,
        )


class _ExplodingDispatcher:
    async def dispatch(self, event):
        raise RuntimeError("boom-secret-token-LEAK")


def _make_client(tmp_path, *, token="DUMMY-BEARER-TOKEN", dispatcher=None, auth_file=None):
    token_path = tmp_path / "bearer_token"
    token_path.write_text(token, encoding="utf-8")
    if auth_file is None:
        auth_file = token_path
    config = GatewayConfig(
        webhook_bearer_token_file=auth_file,
        telegram_bot_token_file=tmp_path / "telegram_token",
        telegram_chat_id="123",
        generic_webhook_url="https://example.invalid/webhook",
        max_payload_bytes=1024,
        max_alerts=10,
    )
    # telegram token file not needed because we inject dispatcher
    dummy = _DummyAdapter()
    disp = dispatcher or NotificationDispatcher([dummy], idempotency=IdempotencyStore())
    from app.security import BearerTokenAuth

    app = create_app(config=config, dispatcher=disp, auth=BearerTokenAuth(token_file=auth_file))
    return app, dummy


def _payload():
    return {
        "version": "4",
        "groupKey": "g1",
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "gw",
        "groupLabels": {"alertname": "HighCpu"},
        "commonLabels": {"alertname": "HighCpu", "severity": "warning", "instance": "n1"},
        "commonAnnotations": {"summary": "s", "description": "d"},
        "externalURL": "http://alertmanager.local",
        "alerts": [
            {
                "status": "firing",
                "labels": {"alertname": "HighCpu", "severity": "warning", "instance": "n1"},
                "annotations": {"summary": "s", "description": "d"},
                "startsAt": "2026-01-01T00:00:00Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "http://prom.local",
                "fingerprint": "fp1",
            }
        ],
    }


def test_missing_auth_rejected_and_not_logged(tmp_path):
    app, dummy = _make_client(tmp_path)
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    with TestClient(app) as client:
        resp = client.post("/webhook/alertmanager", json=_payload())
    assert resp.status_code == 401
    assert resp.json() == {"detail": "unauthorized"}
    assert "WWW-Authenticate" in resp.headers
    assert dummy.calls == 0
    out = stream.getvalue()
    assert "DUMMY-BEARER-TOKEN" not in out
    assert "Authorization" not in out


def test_wrong_auth_rejected(tmp_path):
    app, dummy = _make_client(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            json=_payload(),
            headers={"Authorization": "Bearer wrong-token"},
        )
    assert resp.status_code == 401
    assert dummy.calls == 0


def test_auth_header_not_logged(tmp_path):
    app, _ = _make_client(tmp_path)
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            json=_payload(),
            headers={"Authorization": "Bearer DUMMY-BEARER-TOKEN"},
        )
    assert resp.status_code == 200
    out = stream.getvalue()
    assert "DUMMY-BEARER-TOKEN" not in out
    assert "Authorization" not in out


def test_internal_error_not_exposed(tmp_path):
    app, _ = _make_client(tmp_path, dispatcher=_ExplodingDispatcher())
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            json=_payload(),
            headers={"Authorization": "Bearer DUMMY-BEARER-TOKEN"},
        )
    assert resp.status_code == 500
    body = resp.text
    assert "boom-secret-token-LEAK" not in body
    assert resp.json() == {"detail": "internal error"}


def test_readyz_does_not_expose_secret(tmp_path):
    app, _ = _make_client(tmp_path)
    with TestClient(app) as client:
        resp = client.get("/readyz")
    assert resp.status_code == 200
    body = resp.text
    assert "DUMMY-BEARER-TOKEN" not in body
    assert "telegram_bot_token" not in body
    assert "webhook_bearer_token_file" not in body

def test_raw_payload_not_logged(tmp_path):
    app, _ = _make_client(tmp_path)
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    secret_marker = "PAYLOAD-SHOULD-NOT-APPEAR-IN-LOGS"
    payload = _payload()
    payload["commonAnnotations"]["summary"] = secret_marker
    with TestClient(app) as client:
        resp = client.post(
            "/webhook/alertmanager",
            json=payload,
            headers={"Authorization": "Bearer DUMMY-BEARER-TOKEN"},
        )
    assert resp.status_code == 200
    out = stream.getvalue()
    assert secret_marker not in out
    assert "DUMMY-BEARER-TOKEN" not in out
