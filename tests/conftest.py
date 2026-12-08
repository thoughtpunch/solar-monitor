"""Shared pytest fixtures isolating SQLite DB, widget output, network, and environment."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

# Prevent .env loading before any application module is imported
os.environ["SOLAR_NO_DOTENV"] = "1"

import pytest

from solar_monitor.alerts import reset_cooldowns
from solar_monitor.database import init_db
from solar_monitor.forecast import _sun_cache

_ENV_KEYS_TO_CLEAR = [
    "SOLAR_ADAPTER",
    "SOLAR_ALLOW_CONTROL",
    "SOLAR_OFF_GRID",
    "SOLAR_DATA_DIR",
    "SOLARK_USERNAME",
    "SOLARK_PASSWORD",
    "SOLARK_PLANT_ID",
    "SOLARK_INVERTER_SN",
    "ENPHASE_LOCAL_HOST",
    "ENPHASE_LOCAL_TOKEN",
    "ENPHASE_API_KEY",
    "ENPHASE_ACCESS_TOKEN",
    "ENPHASE_SYSTEM_ID",
    "SOLAREDGE_API_KEY",
    "SOLAREDGE_SITE_ID",
    "TESLA_ACCESS_TOKEN",
    "TESLA_SITE_ID",
    "TESLA_GATEWAY_IP",
    "TESLA_GATEWAY_EMAIL",
    "TESLA_GATEWAY_PASSWORD",
    "FRONIUS_HOST",
    "FRONIUS_ACCESS_KEY_ID",
    "FRONIUS_ACCESS_KEY_VALUE",
    "FRONIUS_PV_SYSTEM_ID",
    "MODBUS_HOST",
    "MODBUS_PORT",
    "MODBUS_UNIT_ID",
    "MODBUS_PROFILE",
    "HA_URL",
    "HA_TOKEN",
    "HA_SOC_ENTITY",
    "HA_PV_ENTITY",
    "HA_LOAD_ENTITY",
    "HA_BATTERY_POWER_ENTITY",
    "HA_GRID_ENTITY",
    "HA_TODAY_ENERGY_ENTITY",
    "HA_BATTERY_INVERT",
    "MQTT_HOST",
    "MQTT_PORT",
    "MQTT_USERNAME",
    "MQTT_PASSWORD",
    "MQTT_TOPIC_PREFIX",
    "SOLAR_ARRAY_PEAK_W",
    "DEMO_SCENARIO",
    "WHATSAPP_PHONE",
    "NTFY_TOPIC",
    "NTFY_URL",
    "IMESSAGE_TO",
    "OPENWEATHER_API_KEY",
    "LATITUDE",
    "LONGITUDE",
    "TZ_OFFSET",
    "BATTERY_CAPACITY_WH",
    "BATTERY_SAFETY_CUTOFF",
    "WEB_HOST",
    "WEB_PORT",
]


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Ensure every test runs completely isolated with zero real .env or desktop side effects."""
    for key in _ENV_KEYS_TO_CLEAR:
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("SOLAR_NO_DOTENV", "1")
    db_path = tmp_path / "test_solar.db"
    widget_path = tmp_path / "widget_data.json"
    monkeypatch.setenv("SOLAR_DB_PATH", str(db_path))
    monkeypatch.setenv("SOLAR_WIDGET_DATA_PATH", str(widget_path))

    reset_cooldowns()
    _sun_cache.clear()
    init_db()
    with patch("solar_monitor.alerts.subprocess.run") as mock_sub:
        mock_sub.return_value.returncode = 0
        yield tmp_path
    reset_cooldowns()
    _sun_cache.clear()
