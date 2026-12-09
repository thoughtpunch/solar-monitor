"""Solar system adapters — Sol-Ark, Enphase, SolarEdge, Tesla, Fronius, Modbus, HA, MQTT & Demo."""

from solar_monitor.adapters.base import (
    AuthenticationError,
    BaseSolarAdapter,
    SolarAdapterError,
    UnsupportedOperationError,
    redact_secrets,
)
from solar_monitor.adapters.demo import DemoSolarAdapter
from solar_monitor.adapters.enphase import EnphaseAdapter
from solar_monitor.adapters.fronius import FroniusAdapter
from solar_monitor.adapters.homeassistant import HomeAssistantAdapter
from solar_monitor.adapters.modbus import ModbusSolarAdapter
from solar_monitor.adapters.mqtt import MqttSolarAdapter
from solar_monitor.adapters.registry import (
    detect_adapter_name,
    get_adapter,
    list_adapters,
    register_adapter,
    resolve_adapter_name,
    unregister_adapter,
)
from solar_monitor.adapters.solaredge import SolarEdgeAdapter
from solar_monitor.adapters.solark import SolArkAdapter
from solar_monitor.adapters.tesla import TeslaAdapter

__all__ = [
    "AuthenticationError",
    "BaseSolarAdapter",
    "DemoSolarAdapter",
    "EnphaseAdapter",
    "FroniusAdapter",
    "HomeAssistantAdapter",
    "ModbusSolarAdapter",
    "MqttSolarAdapter",
    "SolarAdapterError",
    "SolarEdgeAdapter",
    "SolArkAdapter",
    "TeslaAdapter",
    "UnsupportedOperationError",
    "detect_adapter_name",
    "get_adapter",
    "list_adapters",
    "redact_secrets",
    "register_adapter",
    "resolve_adapter_name",
    "unregister_adapter",
]
