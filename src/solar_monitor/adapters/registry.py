"""Adapter registry, aliases, plugin discovery, and environment auto-detection."""

from __future__ import annotations

import logging
import os
from importlib import metadata
from typing import Any

from solar_monitor.adapters.base import BaseSolarAdapter, SolarAdapterError
from solar_monitor.adapters.demo import DemoSolarAdapter
from solar_monitor.adapters.enphase import EnphaseAdapter
from solar_monitor.adapters.fronius import FroniusAdapter
from solar_monitor.adapters.homeassistant import HomeAssistantAdapter
from solar_monitor.adapters.modbus import ModbusSolarAdapter
from solar_monitor.adapters.mqtt import MqttSolarAdapter
from solar_monitor.adapters.solaredge import SolarEdgeAdapter
from solar_monitor.adapters.solark import SolArkAdapter
from solar_monitor.adapters.tesla import TeslaAdapter

logger = logging.getLogger(__name__)

_BUILTIN_NAMES = frozenset(
    {
        "solark",
        "enphase",
        "solaredge",
        "tesla",
        "fronius",
        "modbus",
        "homeassistant",
        "mqtt",
        "demo",
    }
)

_ADAPTERS: dict[str, type[BaseSolarAdapter]] = {
    "solark": SolArkAdapter,
    "enphase": EnphaseAdapter,
    "solaredge": SolarEdgeAdapter,
    "tesla": TeslaAdapter,
    "fronius": FroniusAdapter,
    "modbus": ModbusSolarAdapter,
    "homeassistant": HomeAssistantAdapter,
    "mqtt": MqttSolarAdapter,
    "demo": DemoSolarAdapter,
}

_ALIASES: dict[str, str] = {
    "sol-ark": "solark",
    "mysolark": "solark",
    "envoy": "enphase",
    "enlighten": "enphase",
    "solar-edge": "solaredge",
    "powerwall": "tesla",
    "tesla-powerwall": "tesla",
    "solarweb": "fronius",
    "gen24": "fronius",
    "sunspec": "modbus",
    "modbus-tcp": "modbus",
    "deye-modbus": "modbus",
    "solark-modbus": "modbus",
    "ha": "homeassistant",
    "hass": "homeassistant",
    "solar-assistant": "mqtt",
    "solar_assistant": "mqtt",
    "venus-mqtt": "mqtt",
    "mock": "demo",
    "simulator": "demo",
    "sim": "demo",
}

_plugins_loaded = False


def _load_entrypoint_plugins() -> None:
    """Discover third-party adapters registered under `solar_monitor.adapters`."""
    global _plugins_loaded
    if _plugins_loaded:
        return
    _plugins_loaded = True
    try:
        eps = metadata.entry_points(group="solar_monitor.adapters")
    except Exception:
        return
    for ep in eps:
        ep_name = ep.name.strip().lower()
        if ep_name in _BUILTIN_NAMES:
            logger.warning(
                "Ignoring third-party solar adapter plugin '%s' that conflicts with built-in name",
                ep_name,
            )
            continue
        try:
            cls = ep.load()
            if isinstance(cls, type) and issubclass(cls, BaseSolarAdapter):
                _ADAPTERS[ep_name] = cls
        except Exception as exc:
            logger.warning("Failed to load solar adapter plugin %s: %s", ep.name, exc)


def register_adapter(
    name: str,
    adapter_cls: type[BaseSolarAdapter],
    aliases: list[str] | None = None,
) -> None:
    """Register a custom adapter class at runtime."""
    if not isinstance(adapter_cls, type) or not issubclass(adapter_cls, BaseSolarAdapter):
        raise TypeError("adapter_cls must inherit from BaseSolarAdapter")
    canonical = name.strip().lower()
    _ADAPTERS[canonical] = adapter_cls
    for alias in aliases or []:
        _ALIASES[alias.strip().lower()] = canonical


def unregister_adapter(name: str) -> None:
    """Remove a non-built-in custom adapter and its aliases (useful in tests)."""
    canonical = name.strip().lower()
    if canonical in _BUILTIN_NAMES:
        raise ValueError(f"Cannot unregister built-in adapter '{canonical}'")
    _ADAPTERS.pop(canonical, None)
    for alias in [a for a, target in _ALIASES.items() if target == canonical]:
        _ALIASES.pop(alias, None)


def resolve_adapter_name(name: str) -> str:
    """Resolve an adapter name or alias to its canonical registered name."""
    _load_entrypoint_plugins()
    key = name.strip().lower()
    canonical = _ALIASES.get(key, key)
    if canonical not in _ADAPTERS:
        supported = ", ".join(sorted(_ADAPTERS.keys()))
        raise SolarAdapterError(
            f"Unknown solar adapter '{name}'. Supported adapters: {supported}"
        )
    return canonical


def list_adapters() -> list[dict[str, Any]]:
    """Return descriptive metadata for all registered solar adapters."""
    _load_entrypoint_plugins()
    preferred = [
        "solark",
        "enphase",
        "solaredge",
        "tesla",
        "fronius",
        "modbus",
        "homeassistant",
        "mqtt",
        "demo",
    ]
    ordered_keys = [k for k in preferred if k in _ADAPTERS] + sorted(
        k for k in _ADAPTERS if k not in preferred
    )
    results = []
    for key in ordered_keys:
        cls = _ADAPTERS[key]
        info = cls.describe()
        info["name"] = key
        info["aliases"] = sorted(a for a, target in _ALIASES.items() if target == key)
        results.append(info)
    return results


def detect_adapter_name() -> str:
    """Detect which solar adapter to use from environment variables."""
    explicit = os.getenv("SOLAR_ADAPTER", "").strip()
    if explicit:
        return resolve_adapter_name(explicit)

    if os.getenv("SOLARK_USERNAME") and os.getenv("SOLARK_PASSWORD"):
        return "solark"
    if os.getenv("ENPHASE_LOCAL_HOST") or (
        os.getenv("ENPHASE_API_KEY")
        and os.getenv("ENPHASE_ACCESS_TOKEN")
        and os.getenv("ENPHASE_SYSTEM_ID")
    ):
        return "enphase"
    if os.getenv("SOLAREDGE_API_KEY") and os.getenv("SOLAREDGE_SITE_ID"):
        return "solaredge"
    if os.getenv("TESLA_GATEWAY_IP") or (
        os.getenv("TESLA_ACCESS_TOKEN") and os.getenv("TESLA_SITE_ID")
    ):
        return "tesla"
    if os.getenv("FRONIUS_HOST") or (
        os.getenv("FRONIUS_ACCESS_KEY_ID")
        and os.getenv("FRONIUS_ACCESS_KEY_VALUE")
        and os.getenv("FRONIUS_PV_SYSTEM_ID")
    ):
        return "fronius"
    if os.getenv("MODBUS_HOST"):
        return "modbus"
    if os.getenv("HA_URL") and os.getenv("HA_TOKEN"):
        return "homeassistant"
    if os.getenv("MQTT_HOST"):
        return "mqtt"

    return "demo"


def get_adapter(
    name: str | None = None,
    config: dict[str, Any] | None = None,
) -> BaseSolarAdapter:
    """Instantiate a solar adapter by name (or auto-detect from environment)."""
    _load_entrypoint_plugins()
    canonical = resolve_adapter_name(name) if name else detect_adapter_name()
    cls = _ADAPTERS[canonical]
    return cls(config=config)
