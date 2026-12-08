"""Physics-based Demo / Simulator solar adapter for testing, demos, and AI agents.

Requires zero external API keys or hardware. Uses a smooth, continuous diurnal
battery state-of-charge curve consistent with PV generation and home load.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from solar_monitor.adapters.base import BaseSolarAdapter
from solar_monitor.models import (
    AdapterCapabilities,
    AdapterConfigField,
    ControlActionResult,
    EnergyStats,
    HistoricalPoint,
    InverterMode,
    PowerFlow,
    SystemInfo,
)

_SCENARIOS: dict[str, dict[str, float]] = {
    "normal": {"soc_base": 62.0, "soc_amp": 28.0, "pv_scale": 1.0, "load_scale": 1.0},
    "cloudy": {"soc_base": 46.0, "soc_amp": 18.0, "pv_scale": 0.28, "load_scale": 1.05},
    "low_battery": {"soc_base": 32.0, "soc_amp": 14.0, "pv_scale": 0.35, "load_scale": 1.35},
    "outage_risk": {"soc_base": 28.0, "soc_amp": 16.0, "pv_scale": 0.15, "load_scale": 1.6},
    "charging": {"soc_base": 72.0, "soc_amp": 24.0, "pv_scale": 1.25, "load_scale": 0.75},
}


class DemoSolarAdapter(BaseSolarAdapter):
    """Simulated home solar + 15kWh battery system for zero-config testing & AI demos."""

    name = "demo"
    display_name = "Demo Simulator (Built-in Virtual Solar System)"
    manufacturer = "Solar Monitor Project"
    description = (
        "Built-in physics-based home solar & battery simulator with smooth "
        "diurnal curves, historical backfill synthesis, and stateful control "
        "commands. Zero credentials required."
    )
    docs_url = "https://github.com/thoughtpunch/solar-monitor"
    capabilities = AdapterCapabilities(
        realtime_flow=True,
        energy_stats=True,
        historical_backfill=True,
        local_api=True,
        cloud_api=False,
        set_backup_reserve=True,
        set_operation_mode=True,
        grid_charge_control=True,
        multi_site=False,
    )
    config_fields = (
        AdapterConfigField(
            env_var="DEMO_SCENARIO",
            description="Scenario preset: normal, cloudy, low_battery, outage_risk, charging",
            required=False,
            default="normal",
            example="normal",
        ),
        AdapterConfigField(
            env_var="DEMO_PEAK_PV_W",
            description="Peak midday solar array output in watts",
            required=False,
            default="6500",
            example="6500",
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.scenario: str = str(
            self._get_cfg("scenario", "DEMO_SCENARIO", "normal")
        ).lower()
        if self.scenario not in _SCENARIOS:
            self.scenario = "normal"
        self.peak_pv_w: float = float(
            self._get_cfg("peak_pv_w", "DEMO_PEAK_PV_W", 6500.0)
        )
        self._backup_reserve_pct: float = self.safety_cutoff_pct
        self._operation_mode: str = InverterMode.SELF_CONSUMPTION.value

    def authenticate(self) -> None:
        self._authenticated = True

    def _simulate_at(self, dt: datetime) -> tuple[float, float, float, float, float, bool]:
        """Compute smooth, continuous (soc, pv_w, load_w, batt_w, grid_w, is_charging) at dt."""
        params = _SCENARIOS[self.scenario]
        hour_f = dt.hour + dt.minute / 60.0

        # Solar bell curve between 06:00 and 18:00
        if 6.0 <= hour_f <= 18.0:
            sun_angle = math.sin(math.pi * (hour_f - 6.0) / 12.0)
            pv_w = round(self.peak_pv_w * (sun_angle**1.4) * params["pv_scale"], 1)
        else:
            pv_w = 0.0

        # Realistic home load curve: low overnight (~400W), morning/evening peaks (~950-1300W)
        base_load = 420.0
        morning_bump = 450.0 * math.exp(-((hour_f - 8.5) ** 2) / 3.0)
        evening_bump = 880.0 * math.exp(-((hour_f - 19.5) ** 2) / 5.0)
        load_w = round((base_load + morning_bump + evening_bump) * params["load_scale"], 1)

        # Continuous sinusoidal SOC curve: trough at 06:00, peak at 16:30 (no discontinuities)
        angle = 2.0 * math.pi * ((hour_f - 11.25) / 24.0)
        raw_soc = params["soc_base"] + params["soc_amp"] * math.sin(angle)
        soc = round(max(12.0, min(100.0, raw_soc)), 1)

        off_grid = self._operation_mode == InverterMode.OFF_GRID.value
        net = pv_w - load_w
        if net >= 0:
            if soc >= 99.5:
                is_charging = False
                batt_w = 0.0
                grid_w = 0.0 if off_grid else round(-net, 1)
            else:
                is_charging = True
                batt_w = round(net, 1)
                grid_w = 0.0
        else:
            is_charging = False
            deficit = abs(net)
            if not off_grid and soc <= self._backup_reserve_pct:
                batt_w = 0.0
                grid_w = round(deficit, 1)
            else:
                batt_w = round(deficit, 1)
                grid_w = 0.0

        return soc, pv_w, load_w, batt_w, grid_w, is_charging

    def get_power_flow(self, now: datetime | None = None) -> PowerFlow:
        if not self._authenticated:
            self.authenticate()
        dt = now or datetime.now()
        soc, pv_w, load_w, batt_w, grid_w, is_charging = self._simulate_at(dt)
        return PowerFlow(
            soc=soc,
            pv_power=pv_w,
            load_power=load_w,
            battery_power=batt_w,
            grid_power=grid_w,
            is_charging=is_charging,
            grid_connected=self._operation_mode != InverterMode.OFF_GRID.value,
            inverter_temp_c=34.2,
            battery_temp_c=26.8,
            timestamp=dt.isoformat(timespec="seconds"),
            adapter=self.name,
            site_id="demo-home-01",
            raw={"scenario": self.scenario, "simulated": True},
        )

    def get_energy_stats(self, now: datetime | None = None) -> EnergyStats:
        if not self._authenticated:
            self.authenticate()
        dt = now or datetime.now()
        scale = _SCENARIOS[self.scenario]["pv_scale"]
        hour_f = dt.hour + dt.minute / 60.0
        day_fraction = max(0.0, min(1.0, (hour_f - 6.0) / 12.0))
        full_day_kwh = (self.peak_pv_w / 1000.0) * 5.2 * scale
        etoday = round(full_day_kwh * day_fraction, 2)
        return EnergyStats(
            etoday=etoday,
            emonth=round(full_day_kwh * max(1, dt.day) * 0.88, 1),
            eyear=round(full_day_kwh * 215.0, 1),
            etotal=round(full_day_kwh * 640.0, 1),
            load_today_kwh=round(14.5 * (hour_f / 24.0), 2),
            grid_import_today_kwh=0.4,
            grid_export_today_kwh=round(max(0.0, etoday - 10.0), 2),
            self_consumption_pct=86.5,
        )

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id="demo-home-01",
            site_name=f"Demo Solar Home ({self.scenario})",
            inverter_model="Virtual Hybrid 12kW",
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            backup_reserve_pct=self._backup_reserve_pct,
            operation_mode=self._operation_mode,
            firmware_version="sim-0.1.0",
            connection_mode="simulated",
            capabilities=self.get_capabilities(),
        )

    def get_historical_day(self, date_str: str) -> list[HistoricalPoint]:
        base = datetime.strptime(date_str, "%Y-%m-%d")
        now = datetime.now()
        points: list[HistoricalPoint] = []
        for minute_of_day in range(0, 24 * 60, 5):
            hh, mm = divmod(minute_of_day, 60)
            dt = base.replace(hour=hh, minute=mm, second=0)
            if dt > now:
                break
            soc, pv_w, load_w, batt_w, grid_w, is_charging = self._simulate_at(dt)
            points.append(
                HistoricalPoint(
                    timestamp=dt.isoformat(timespec="seconds"),
                    soc=soc,
                    pv_power=pv_w,
                    load_power=load_w,
                    battery_power=batt_w,
                    grid_power=grid_w,
                    is_charging=is_charging,
                )
            )
        return points

    def set_backup_reserve(
        self, reserve_pct: float, dry_run: bool = True
    ) -> ControlActionResult:
        if not 0.0 <= reserve_pct <= 100.0:
            raise ValueError("reserve_pct must be between 0 and 100")

        prev = self._backup_reserve_pct
        if dry_run:
            return ControlActionResult(
                success=True,
                adapter=self.name,
                action="set_backup_reserve",
                dry_run=True,
                previous_value=prev,
                new_value=reserve_pct,
                message=(
                    f"[DRY RUN] Would update Demo backup reserve from "
                    f"{prev:.0f}% to {reserve_pct:.0f}%."
                ),
            )
        self._backup_reserve_pct = reserve_pct
        return ControlActionResult(
            success=True,
            adapter=self.name,
            action="set_backup_reserve",
            dry_run=False,
            previous_value=prev,
            new_value=reserve_pct,
            message=f"Updated Demo backup reserve from {prev:.0f}% to {reserve_pct:.0f}%.",
        )

    def set_operation_mode(
        self, mode: InverterMode | str, dry_run: bool = True
    ) -> ControlActionResult:
        normalized = InverterMode(mode) if isinstance(mode, str) else mode
        prev = self._operation_mode
        if dry_run:
            return ControlActionResult(
                success=True,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=True,
                previous_value=prev,
                new_value=normalized.value,
                message=(
                    f"[DRY RUN] Would change Demo operating mode from "
                    f"'{prev}' to '{normalized.value}'."
                ),
            )
        self._operation_mode = normalized.value
        return ControlActionResult(
            success=True,
            adapter=self.name,
            action="set_operation_mode",
            dry_run=False,
            previous_value=prev,
            new_value=normalized.value,
            message=f"Changed Demo operating mode from '{prev}' to '{normalized.value}'.",
        )
