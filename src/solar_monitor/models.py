"""Normalized data models for universal home solar & battery monitoring."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class InverterMode(str, Enum):
    """Normalized operating modes supported across hybrid solar inverters."""

    SELF_CONSUMPTION = "self_consumption"
    BACKUP_ONLY = "backup_only"
    TIME_OF_USE = "time_of_use"
    GRID_CHARGE = "grid_charge"
    OFF_GRID = "off_grid"


@dataclass
class AdapterConfigField:
    """Describes an environment/configuration parameter for an adapter."""

    env_var: str
    description: str
    required: bool = True
    secret: bool = False
    default: str | None = None
    example: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AdapterCapabilities:
    """Feature flags advertising what a solar adapter supports."""

    realtime_flow: bool = True
    energy_stats: bool = True
    historical_backfill: bool = False
    local_api: bool = False
    cloud_api: bool = True
    set_backup_reserve: bool = False
    set_operation_mode: bool = False
    grid_charge_control: bool = False
    multi_site: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PowerFlow:
    """Normalized instantaneous power flow & battery state snapshot."""

    soc: float  # State of charge 0-100 (%)
    pv_power: float  # Solar PV generation (W, >= 0)
    load_power: float  # Home consumption (W, >= 0)
    battery_power: float  # Battery power magnitude (W, >= 0)
    grid_power: float  # Grid power (W; positive = import, negative = export)
    is_charging: bool  # True when battery is actively charging
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    grid_connected: bool = True
    generator_power: float = 0.0
    inverter_temp_c: float | None = None
    battery_temp_c: float | None = None
    adapter: str = "unknown"
    site_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def to_battery(self) -> bool:
        """Backward-compatible alias matching SolArk flow objects."""
        return self.is_charging

    def to_dict(self, include_raw: bool = False) -> dict[str, Any]:
        data = asdict(self)
        if not include_raw:
            data.pop("raw", None)
        return data


@dataclass
class EnergyStats:
    """Normalized cumulative energy production and consumption statistics (kWh)."""

    etoday: float = 0.0  # PV generation today (kWh)
    emonth: float = 0.0  # PV generation this month (kWh)
    eyear: float = 0.0  # PV generation this year (kWh)
    etotal: float = 0.0  # Lifetime PV generation (kWh)
    load_today_kwh: float | None = None
    grid_import_today_kwh: float | None = None
    grid_export_today_kwh: float | None = None
    battery_charge_today_kwh: float | None = None
    battery_discharge_today_kwh: float | None = None
    self_consumption_pct: float | None = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SystemInfo:
    """Static and semi-static metadata about the solar/battery installation."""

    adapter: str
    display_name: str
    site_id: str
    site_name: str = "Home Solar"
    inverter_model: str = "Unknown"
    battery_capacity_wh: float = 15000.0
    safety_cutoff_pct: float = 20.0
    backup_reserve_pct: float | None = None
    operation_mode: str | None = None
    firmware_version: str | None = None
    connection_mode: str = "cloud"  # "cloud", "local", "hybrid", "simulated"
    capabilities: AdapterCapabilities = field(default_factory=AdapterCapabilities)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HistoricalPoint:
    """Single historical telemetry interval point (typically 5-15 min resolution)."""

    timestamp: str  # ISO-8601 timestamp
    soc: float | None
    pv_power: float
    load_power: float
    battery_power: float
    grid_power: float
    is_charging: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ControlActionResult:
    """Auditable result of an inverter/battery control command."""

    success: bool
    adapter: str
    action: str
    dry_run: bool
    message: str
    previous_value: Any = None
    new_value: Any = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HealthStatus:
    """Connectivity and authentication health check result."""

    healthy: bool
    adapter: str
    connection_mode: str
    latency_ms: float | None = None
    message: str = "OK"
    details: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
