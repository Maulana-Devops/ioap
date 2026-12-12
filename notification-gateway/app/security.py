"""Authentication helpers for the Notification Gateway.

Bearer tokens are read from secret files and compared in constant time.
No token or Authorization header value is ever logged or returned to clients.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from pathlib import Path

from app.adapters.base import read_secret_file


class AuthenticationError(Exception):
    """Raised when a request is not authenticated."""


class AuthConfigurationError(Exception):
    """Raised when authentication is not configured safely."""


@dataclass(frozen=True, slots=True)
class BearerTokenAuth:
    """Validate Bearer tokens against a secret file."""

    token_file: Path

    def __post_init__(self) -> None:
        # Fail closed on misconfiguration.
        if not isinstance(self.token_file, Path):
            raise AuthConfigurationError("bearer token file is not configured")

    def read_token(self) -> str:
        """Read the configured token without exposing it in errors."""

        try:
            return read_secret_file(self.token_file, label="webhook bearer token")
        except Exception as exc:  # noqa: BLE001 - normalized to auth config error
            raise AuthConfigurationError("authentication is not configured") from exc

    def is_ready(self) -> bool:
        """Return True only when the configured token can be read."""

        try:
            self.read_token()
        except AuthConfigurationError:
            return False
        return True

    def authenticate_header(self, authorization: str | None) -> None:
        """Validate an Authorization header value.

        Raises:
            AuthenticationError: when the header is missing or invalid.
            AuthConfigurationError: when the server cannot authenticate safely.
        """

        expected = self.read_token()
        if not authorization:
            raise AuthenticationError("missing bearer token")

        scheme, _, provided = authorization.partition(" ")
        if scheme.lower() != "bearer" or not provided:
            raise AuthenticationError("invalid bearer token")

        if not hmac.compare_digest(provided, expected):
            raise AuthenticationError("invalid bearer token")
