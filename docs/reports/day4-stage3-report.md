# Day 4 Stage 3 Report — HTTP API, Dispatcher, and Idempotency

## Scope

Stage 3 adds the Notification Gateway HTTP surface and delivery coordination:

- FastAPI endpoints: `POST /webhook/alertmanager`, `GET /healthz`, `GET /readyz`
- Bearer authentication from a secret file (fail-closed)
- Dispatcher fan-out to Telegram + Generic Webhook adapters
- In-memory per-event/per-channel idempotency (TTL + capacity bound)
- Unit tests using mock adapters and dummy credentials (no real network)

This stage does **not** change Alertmanager routing, Docker Compose, Prometheus rules, or any live secret.

## Files Created/Changed

Created:
- `notification-gateway/app/security.py`
- `notification-gateway/app/dispatcher.py`
- `notification-gateway/app/main.py`
- `notification-gateway/tests/test_security.py`
- `notification-gateway/tests/test_api.py`
- `notification-gateway/tests/test_dispatcher.py`
- `docs/reports/day4-stage3-report.md`

Changed:
- `notification-gateway/requirements.txt` (added `fastapi==0.116.1`, `uvicorn==0.35.0`; kept existing pins)
- `notification-gateway/pyproject.toml` (pytest warning filter for Starlette TestClient/anyio deprecation)
- `notification-gateway/tests/conftest.py` (same warning filter for consistent local/CI behavior)

Not changed (by design): `docker-compose.yml`, `monitoring/alertmanager/**`, `monitoring/prometheus/**`, `.env`, `.env.example`, Day 1-2 Stage 1-2 adapter/model/normalize implementations except no-op formatting/import order checks.

## HTTP Contract

### `GET /healthz`
- Purpose: liveness only (process is up).
- Auth: none.
- Response: `200 {"status":"ok"}`.
- No config/secret exposure, no external calls.

### `GET /readyz`
- Purpose: readiness (safe to receive traffic).
- Auth: none.
- Checks: auth token file is readable, dispatcher has configured adapters.
- Response: `200 {"status":"ready"}` or `503 {"status":"not_ready"}`.
- No config/secret values are returned.

### `POST /webhook/alertmanager`
- Auth: `Authorization: Bearer <token>` required (constant-time compare).
- Content-Type: `application/json` only.
- Max body: `1 MiB` (413 when exceeded).
- Max alerts: `100` (400 when exceeded).
- Payload: validated/normalized using existing Pydantic models + `normalize_alertmanager_payload()`.

Responses:
- `200` — all channels delivered successfully (including previously successful duplicates)
- `400` — invalid JSON/payload or too many alerts
- `401` — missing/invalid bearer token (`WWW-Authenticate: Bearer`)
- `413` — payload too large
- `415` — unsupported media type
- `500` — internal error (generic body, no details)
- `502` — one or more channels failed after adapter retries
- `503` — not ready / auth not configured / dispatcher unavailable / idempotency capacity unavailable

Error responses are generic and never include credentials, raw payloads, or internal exception strings.

## Authentication

- `BearerTokenAuth` reads the token from `GatewayConfig.webhook_bearer_token_file`.
- Comparison uses `hmac.compare_digest`.
- Missing/unreadable/empty token file => fail closed (`503` readiness / auth config error).
- Token and `Authorization` header are never logged and never included in responses.

## Dispatcher

- `NotificationDispatcher` fans out a `NormalizedEvent` to configured adapters.
- Adapters remain synchronous (Stage 2 contract). The dispatcher runs them via `asyncio.to_thread()` so FastAPI's event loop is not blocked.
- Bounded concurrency uses an `asyncio.Semaphore` (default 4).
- Each channel is handled independently (`asyncio.gather`); one channel failure/exception does not prevent other channels from being attempted.
- Adapter retry/timeout logic remains inside adapters (no duplicated retry loops in dispatcher).

## Idempotency

- In-memory store keyed by `(event_id, channel)`.
- Successes are cached for TTL (default 900s / 15 minutes) and reused (`duplicate=true`) without re-sending.
- Failures are **not** cached as success; the entry is removed so Alertmanager retries can retry failed channels.
- Concurrent duplicate requests for the same event/channel wait for the in-flight delivery and share the result; no double-send.
- Cache is bounded (`max_entries`, default 1024). Expired successes are purged; oldest successes are evicted when full. If full of in-flight entries, dispatch returns unavailable (`503`).

Limitation (documented): in-memory cache is lost on process restart; this provides best-effort dedupe, **not** persistent/exactly-once delivery.

## Alertmanager Retry Behavior

- On partial failure the gateway returns `502` (non-2xx), so Alertmanager can retry.
- Because successful channels are cached per `event_id`, retries only resend failed channels.
- A later Alertmanager retry after process restart may resend previously successful channels (cache loss).

## Health vs Readiness

- **Health (`/healthz`)**: process is alive. Useful for container liveness.
- **Readiness (`/readyz`)**: process can safely accept work (auth secret readable, adapters configured). Useful for routing/rollout gating.

## How To Run Tests Locally

```bash
cd ~/projects/ioap
python3 -m venv /tmp/ioap-venv
/tmp/ioap-venv/bin/pip install -r notification-gateway/requirements.txt
cd notification-gateway
PYTHONPYCACHEPREFIX=/tmp/ioap-pycache /tmp/ioap-venv/bin/pytest -q -W error
```

Or from repo root:

```bash
cd ~/projects/ioap
PYTHONPYCACHEPREFIX=/tmp/ioap-pycache /tmp/ioap-venv/bin/pytest -q -W error
```

No real Telegram/webhook endpoints are contacted by tests.
