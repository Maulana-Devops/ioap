"""Delivery adapters for the IOAP Notification Gateway."""

from app.adapters.base import (
    AdapterConfigurationError,
    BaseAdapter,
    DeliveryResult,
    RetryPolicy,
    read_secret_file,
)
from app.adapters.telegram import TelegramAdapter
from app.adapters.webhook import WebhookAdapter

__all__ = [
    "AdapterConfigurationError",
    "BaseAdapter",
    "DeliveryResult",
    "RetryPolicy",
    "TelegramAdapter",
    "WebhookAdapter",
    "read_secret_file",
]
