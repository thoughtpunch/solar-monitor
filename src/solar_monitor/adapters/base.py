"""Abstract base class for home solar system adapters."""

from __future__ import annotations

import os
import re
import time
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from typing import Any

from solar_monitor.models import (
    AdapterCapabilities,
    AdapterConfigField,
    ControlActionResult,
    EnergyStats,
    HealthStatus,
    HistoricalPoint,
    InverterMode,
    PowerFlow,
    SystemInfo,
)

_SECRET_QUERY_RE = re.compile(
    r"([?&](?:api_key|key|appid|access_token|token)=)[^&\s'\"]+", re.IGNORECASE
)


def redact_secrets(text: str) -> str:
    """Strip query-string API keys and tokens from error text before logging or returning."""
    return _SECRET_QUERY_RE.sub(r"\1REDACTED", text)


class SolarAdapterError(Exception):
    """Base exception raised by solar system adapters."""


class AuthenticationError(SolarAdapterError):
    """Raised when authenticating with a solar API or gateway fails."""


class UnsupportedOperationError(SolarAdapterError):
    """Raised when an adapter does not support a requested operation."""


class BaseSolarAdapter(ABC):
    """Common interface implemented by all home solar monitoring adapters."""

    name: str = "base"
    display_name: str = "Base Solar Adapter"
    manufacturer: str = "Generic"
    description: str = "Abstract solar adapter"
    docs_url: str = ""
    capabilities: AdapterCapabilities = AdapterCapabilities()
    config_fields: tuple[AdapterConfigField, ...] = ()

    def __init__(self, config: dict[str, Any] | None = None):
        self.config: dict[str, Any] = dict(config or {})
        self._authenticated: bool = False

    def _get_cfg(
        self,
        key: str,
        env_var: str | None = None,
        default: Any = None,
    ) -> Any:
        """Resolve a config option from explicit dict first, then environment."""
        if key in self.config and self.config[key] not in (None, ""):
            return self.config[key]
        if env_var:
            val = os.getenv(env_var)
            if val not in (None, ""):
                return val
        return default

    @property
    def battery_capacity_wh(self) -> float:
        val = float(
            self._get_cfg("battery_capacity_wh", "BATTERY_CAPACITY_WH", 15000.0)
        )
        if val <= 0:
            raise ValueError("BATTERY_CAPACITY_WH must be positive")
        return val

    @property
    def safety_cutoff_pct(self) -> float:
        val = float(
            self._get_cfg("safety_cutoff_pct", "BATTERY_SAFETY_CUTOFF", 20.0)
        )
        return max(0.0, min(100.0, val))

    def is_live_control_allowed(self) -> bool:
        """Server-side opt-in gate required for live (non-dry-run) hardware control writes."""
        if self.name == "demo":
            return True
        raw = str(
            self._get_cfg("allow_control", "SOLAR_ALLOW_CONTROL", "false")
        ).strip().lower()
        return raw in ("1", "true", "yes")

    def get_capabilities(self) -> AdapterCapabilities:
        """Return effective capabilities for this configured adapter instance."""
        return self.capabilities

    @abstractmethod
    def authenticate(self) -> None:
        """Authenticate or verify credentials with the solar system."""

    @abstractmethod
    def get_power_flow(self) -> PowerFlow:
        """Return current instantaneous power flow and battery SOC."""

    @abstractmethod
    def get_energy_stats(self) -> EnergyStats:
        """Return today/month/year/lifetime energy production totals."""

    @abstractmethod
    def get_system_info(self) -> SystemInfo:
        """Return metadata and capabilities for the monitored site."""

    def get_historical_day(self, date_str: str) -> list[HistoricalPoint]:
        """Fetch interval telemetry for a single YYYY-MM-DD date."""
        raise UnsupportedOperationError(
            f"Adapter '{self.name}' does not support historical day backfill."
        )

    def get_historical_range(
        self, start_date: str, end_date: str
    ) -> list[HistoricalPoint]:
        """Fetch historical readings across an inclusive date range."""
        start = datetime.strptime(start_date, "%Y-%m-%d")
        end = datetime.strptime(end_date, "%Y-%m-%d")
        if end < start:
            raise ValueError("end_date must be on or after start_date")

        points: list[HistoricalPoint] = []
        cursor = start
        while cursor <= end:
            points.extend(self.get_historical_day(cursor.strftime("%Y-%m-%d")))
            cursor += timedelta(days=1)
        return points

    def set_backup_reserve(
        self, reserve_pct: float, dry_run: bool = True
    ) -> ControlActionResult:
        """Adjust minimum battery backup reserve percentage (0-100). Defaults to dry_run=True."""
        if not 0.0 <= reserve_pct <= 100.0:
            raise ValueError("reserve_pct must be between 0 and 100")
        if not self.get_capabilities().set_backup_reserve:
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_backup_reserve",
                dry_run=dry_run,
                new_value=reserve_pct,
                message=(
                    f"Adapter '{self.display_name}' does not support remote "
                    "backup reserve control."
                ),
            )
        raise UnsupportedOperationError(
            f"Adapter '{self.name}' advertises set_backup_reserve but did not implement it."
        )

    def set_operation_mode(
        self, mode: InverterMode | str, dry_run: bool = True
    ) -> ControlActionResult:
        """Change inverter operating mode. Defaults to dry_run=True."""
        normalized_mode = InverterMode(mode) if isinstance(mode, str) else mode
        if not self.get_capabilities().set_operation_mode:
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=dry_run,
                new_value=normalized_mode.value,
                message=(
                    f"Adapter '{self.display_name}' does not support remote "
                    "operation mode control."
                ),
            )
        raise UnsupportedOperationError(
            f"Adapter '{self.name}' advertises set_operation_mode but did not implement it."
        )

    def health_check(self) -> HealthStatus:
        """Perform a live connectivity check by authenticating and reading power flow."""
        start = time.monotonic()
        conn_mode = "unknown"
        try:
            info = self.get_system_info()
            conn_mode = info.connection_mode
            if not self._authenticated:
                self.authenticate()
            flow = self.get_power_flow()
            latency_ms = round((time.monotonic() - start) * 1000, 1)
            return HealthStatus(
                healthy=True,
                adapter=self.name,
                connection_mode=conn_mode,
                latency_ms=latency_ms,
                message=f"Connected to {self.display_name} (SOC {flow.soc:.0f}%)",
                details={
                    "site_id": info.site_id,
                    "soc": flow.soc,
                    "pv_power_w": flow.pv_power,
                    "load_power_w": flow.load_power,
                },
            )
        except Exception as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 1)
            safe_err = redact_secrets(str(exc))
            return HealthStatus(
                healthy=False,
                adapter=self.name,
                connection_mode=conn_mode,
                latency_ms=latency_ms,
                message=f"Health check failed: {safe_err}",
                details={"error": safe_err},
            )

    @classmethod
    def describe(cls) -> dict[str, Any]:
        """Return machine-readable catalog metadata for CLI and MCP discovery."""
        return {
            "name": cls.name,
            "display_name": cls.display_name,
            "manufacturer": cls.manufacturer,
            "description": cls.description,
            "docs_url": cls.docs_url,
            "capabilities": cls.capabilities.to_dict(),
            "config_fields": [f.to_dict() for f in cls.config_fields],
        }
