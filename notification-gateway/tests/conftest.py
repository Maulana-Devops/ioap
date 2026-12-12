"""Test path setup and shared fixtures for the gateway test suite."""

from __future__ import annotations

import logging
import sys
import warnings
from pathlib import Path

import pytest

GATEWAY_ROOT = Path(__file__).resolve().parents[1]
TESTS_ROOT = Path(__file__).resolve().parent

for path in (GATEWAY_ROOT, TESTS_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

# Starlette TestClient (used by FastAPI) triggers a known anyio deprecation
# warning on some versions. This is not emitted by gateway code.
warnings.filterwarnings(
    "ignore",
    message=r"The anyio\.abc\.BlockingPortal alias is deprecated.*",
    category=DeprecationWarning,
)


@pytest.fixture(autouse=True)
def _reset_gateway_logging():
    """Detach gateway log handlers after each test."""

    yield
    logger = logging.getLogger("ioap.gateway")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(logging.NOTSET)
    logger.propagate = True
