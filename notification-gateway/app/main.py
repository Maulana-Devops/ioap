"""FastAPI application for the IOAP Notification Gateway."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.adapters.base import RetryPolicy
from app.adapters.telegram import TelegramAdapter
from app.adapters.webhook import WebhookAdapter
from app.config import GatewayConfig
from app.dispatcher import (
    DispatcherUnavailableError,
    IdempotencyStore,
    NotificationDispatcher,
)
from app.normalize import normalize_alertmanager_payload
from app.observability import configure_logging
from app.security import AuthConfigurationError, AuthenticationError, BearerTokenAuth


class ServiceState:
    """Runtime state attached to the FastAPI app."""

    def __init__(
        self,
        *,
        config: GatewayConfig,
        dispatcher: NotificationDispatcher,
        auth: BearerTokenAuth,
    ) -> None:
        self.config = config
        self.dispatcher = dispatcher
        self.auth = auth
        self.ready = False
        self.startup_error: str | None = None


def _build_dispatcher(config: GatewayConfig) -> NotificationDispatcher:
    retry_policy = RetryPolicy(
        max_attempts=config.delivery_max_attempts,
        timeout_seconds=config.delivery_timeout_seconds,
    )
    adapters = []
    if config.telegram_bot_token_file and config.telegram_chat_id:
        adapters.append(
            TelegramAdapter(
                token_file=config.telegram_bot_token_file,
                chat_id=config.telegram_chat_id,
                api_base=config.telegram_api_base,
                retry_policy=retry_policy,
            )
        )
    if config.generic_webhook_url:
        adapters.append(
            WebhookAdapter(
                url=config.generic_webhook_url,
                token_file=config.generic_webhook_token_file,
                retry_policy=retry_policy,
            )
        )
    store = IdempotencyStore(ttl_seconds=config.idempotency_ttl_seconds)
    return NotificationDispatcher(adapters, idempotency=store)


def _build_state(config: GatewayConfig) -> ServiceState:
    auth_file = config.webhook_bearer_token_file
    if auth_file is None:
        # Fail closed: no auth configured means no service.
        # Use a deliberately missing path so readiness/auth checks fail closed.
        auth = BearerTokenAuth(token_file=Path("/__ioap_missing_bearer_token__"))
        state = ServiceState(config=config, dispatcher=_build_dispatcher(config), auth=auth)
        state.ready = False
        state.startup_error = "authentication is not configured"
        return state
    auth = BearerTokenAuth(token_file=auth_file)
    state = ServiceState(config=config, dispatcher=_build_dispatcher(config), auth=auth)
    return state


def create_app(
    *,
    config: GatewayConfig | None = None,
    dispatcher: NotificationDispatcher | None = None,
    auth: BearerTokenAuth | None = None,
) -> FastAPI:
    """Create the FastAPI application."""

    cfg = config or GatewayConfig.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(cfg.log_level)
        if dispatcher is None or auth is None:
            state = _build_state(cfg)
            if dispatcher is not None:
                state.dispatcher = dispatcher
            if auth is not None:
                state.auth = auth
        else:
            state = ServiceState(config=cfg, dispatcher=dispatcher, auth=auth)

        # Readiness: config, auth secret readable, adapters initialized.
        adapters = getattr(state.dispatcher, "adapters", ())
        has_adapters = len(adapters) > 0
        auth_ready = False
        auth_error: str | None = None
        try:
            auth_ready = state.auth.is_ready()
        except AuthConfigurationError:
            auth_ready = False
            auth_error = "authentication is not configured"
        except Exception:  # noqa: BLE001
            auth_ready = False
            auth_error = "authentication is not configured"

        injected = dispatcher is not None or auth is not None
        state.ready = has_adapters and auth_ready and state.startup_error is None
        if not has_adapters and state.startup_error is None:
            # Allow injected test dispatchers without adapter attributes.
            if injected and dispatcher is not None:
                state.ready = auth_ready and state.startup_error is None
            else:
                state.startup_error = "no delivery channels are configured"
        if not auth_ready and state.startup_error is None:
            state.startup_error = auth_error or "authentication is not configured"
        app.state.service = state
        try:
            yield
        finally:
            for adapter in getattr(state.dispatcher, "adapters", ()):
                close = getattr(adapter, "close", None)
                if callable(close):
                    close()

    app = FastAPI(
        title="IOAP Notification Gateway",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, __: RequestValidationError) -> JSONResponse:
        # Keep response generic and consistent with manual payload validation.
        return JSONResponse(status_code=400, content={"detail": "invalid payload"})

    @app.exception_handler(AuthenticationError)
    async def _auth_error(_: Request, __: AuthenticationError) -> JSONResponse:
        return JSONResponse(
            status_code=401,
            content={"detail": "unauthorized"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(AuthConfigurationError)
    async def _auth_config_error(_: Request, __: AuthConfigurationError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "service unavailable"})

    @app.exception_handler(DispatcherUnavailableError)
    async def _dispatcher_unavailable(_: Request, __: DispatcherUnavailableError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "service unavailable"})

    def get_state(request: Request) -> ServiceState:
        return request.app.state.service

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(request: Request) -> JSONResponse:
        state = get_state(request)
        if state.ready:
            return JSONResponse(status_code=200, content={"status": "ready"})
        return JSONResponse(status_code=503, content={"status": "not_ready"})

    @app.post("/webhook/alertmanager")
    async def webhook_alertmanager(request: Request) -> JSONResponse:
        state = get_state(request)

        # Fail closed when auth is not ready/configured.
        if not state.ready and state.startup_error == "authentication is not configured":
            return JSONResponse(status_code=503, content={"detail": "service unavailable"})

        # Authentication (before reading/parsing request body).
        try:
            state.auth.authenticate_header(request.headers.get("authorization"))
        except AuthenticationError:
            return JSONResponse(
                status_code=401,
                content={"detail": "unauthorized"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        except AuthConfigurationError:
            return JSONResponse(status_code=503, content={"detail": "service unavailable"})

        # Content-Type validation
        content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            return JSONResponse(status_code=415, content={"detail": "unsupported media type"})

        # Body size limit (Content-Length when present, then actual bytes)
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                declared = int(content_length)
            except ValueError:
                return JSONResponse(status_code=400, content={"detail": "invalid request"})
            if declared > state.config.max_payload_bytes:
                return JSONResponse(status_code=413, content={"detail": "payload too large"})

        body = await request.body()
        if len(body) > state.config.max_payload_bytes:
            return JSONResponse(status_code=413, content={"detail": "payload too large"})

        # JSON parsing
        try:
            payload = json_loads_bytes(body)
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "invalid json"})

        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"detail": "invalid payload"})

        # Pre-check alert count before full normalization for clear 400.
        alerts = payload.get("alerts")
        if isinstance(alerts, list) and len(alerts) > state.config.max_alerts:
            return JSONResponse(status_code=400, content={"detail": "too many alerts"})

        try:
            event = normalize_alertmanager_payload(payload)
        except ValidationError:
            return JSONResponse(status_code=400, content={"detail": "invalid payload"})
        except Exception:  # noqa: BLE001
            return JSONResponse(status_code=400, content={"detail": "invalid payload"})

        if event.alert_count > state.config.max_alerts:
            return JSONResponse(status_code=400, content={"detail": "too many alerts"})

        try:
            result = await state.dispatcher.dispatch(event)
        except DispatcherUnavailableError:
            return JSONResponse(status_code=503, content={"detail": "service unavailable"})
        except Exception:  # noqa: BLE001 - no internal details
            return JSONResponse(status_code=500, content={"detail": "internal error"})

        response = result.as_dict()
        if result.success:
            return JSONResponse(status_code=200, content=response)
        return JSONResponse(status_code=502, content=response)

    return app


def json_loads_bytes(body: bytes) -> Any:
    """Parse JSON bytes without accepting non-object top-level surprises later."""
    import json

    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid json") from exc
