"""Config tests for Stage 4B-safe adapter endpoint wiring."""

from __future__ import annotations

from app.config import GatewayConfig


def test_telegram_api_base_defaults_to_official():
    cfg = GatewayConfig.from_env({})
    assert cfg.telegram_api_base == "https://api.telegram.org"


def test_telegram_api_base_can_be_overridden_for_local_mock():
    cfg = GatewayConfig.from_env({"TELEGRAM_API_BASE_URL": "http://mock-telegram:8081/"})
    assert cfg.telegram_api_base == "http://mock-telegram:8081/"

def test_delivery_retry_settings_are_configurable_for_mock_tests():
    cfg = GatewayConfig.from_env(
        {
            "NOTIFICATION_GATEWAY_DELIVERY_MAX_ATTEMPTS": "2",
            "NOTIFICATION_GATEWAY_DELIVERY_TIMEOUT_SECONDS": "1.5",
        }
    )
    assert cfg.delivery_max_attempts == 2
    assert cfg.delivery_timeout_seconds == 1.5
