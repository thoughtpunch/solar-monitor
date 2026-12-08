"""Model Context Protocol (MCP) server for universal home solar & battery systems.

Exposes read, forecast, what-if simulation, historical analytics, and safe
dry-run-first inverter control to Claude Code, OpenAI Codex, Antigravity (AGY),
Cursor, and any MCP-compatible AI agent over stdio or Streamable HTTP.
"""

from __future__ import annotations

import argparse
import json
import logging
import threading
from datetime import datetime
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from solar_monitor import __version__, load_env
from solar_monitor.adapters import (
    BaseSolarAdapter,
    detect_adapter_name,
    get_adapter,
    list_adapters,
    redact_secrets,
    resolve_adapter_name,
)
from solar_monitor.advisor import advise_solar_surplus
from solar_monitor.alerts import evaluate_situational_alerts
from solar_monitor.analyze import get_analysis_report
from solar_monitor.backfill import backfill as run_backfill
from solar_monitor.database import (
    get_average_nighttime_load,
    get_average_usage_by_hour,
    get_daily_summaries,
    get_daily_summary,
    get_db_stats,
    get_hourly_load_profile,
    get_peak_usage,
    get_recent_alerts,
    get_recent_readings,
    init_db,
)
from solar_monitor.diagnostics import diagnose_system
from solar_monitor.forecast import (
    forecast_battery,
    forecast_overnight,
    simulate_scenario,
)
from solar_monitor.irradiance import get_irradiance_forecast
from solar_monitor.models import InverterMode
from solar_monitor.tou import plan_tou_schedule
from solar_monitor.weather import (
    estimate_solar_factor,
    get_current_weather,
    get_tomorrow_cloud_forecast,
)

logger = logging.getLogger(__name__)

_LOCAL_READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_EXTERNAL_READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)
_LOCAL_WRITE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)
_CONTROL_WRITE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=True,
)


def _json_dumps(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


def _validate_pct(name: str, value: float | None) -> float | None:
    if value is None:
        return None
    if not 0.0 <= float(value) <= 100.0:
        raise ValueError(f"{name} must be between 0 and 100 (got {value})")
    return float(value)


def _validate_positive(name: str, value: float | None) -> float | None:
    if value is None:
        return None
    if float(value) <= 0.0:
        raise ValueError(f"{name} must be positive (got {value})")
    return float(value)


def _validate_date(name: str, value: str | None) -> str | None:
    if value is None:
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"{name} must be in YYYY-MM-DD format (got '{value}')") from exc
    return value


def create_mcp_server(default_adapter: str | None = None) -> MCPServer:
    """Create and configure an isolated Solar Monitor MCP server instance."""
    pinned_default = (
        resolve_adapter_name(default_adapter) if default_adapter else None
    )
    init_db()

    # Instance-scoped, thread-safe adapter cache keyed by canonical adapter name
    adapter_cache: dict[str, BaseSolarAdapter] = {}
    cache_lock = threading.Lock()

    def _active_name(requested: str | None = None) -> str:
        if requested:
            return resolve_adapter_name(requested)
        if pinned_default:
            return pinned_default
        return detect_adapter_name()

    def _get_active_adapter(adapter: str | None = None) -> BaseSolarAdapter:
        canonical = _active_name(adapter)
        with cache_lock:
            if canonical not in adapter_cache:
                inst = get_adapter(canonical)
                inst.authenticate()
                adapter_cache[canonical] = inst
            return adapter_cache[canonical]

    server = MCPServer(
        name="solar-monitor",
        instructions=(
            "Universal home solar & battery monitoring MCP server supporting "
            "Sol-Ark, Enphase, SolarEdge, Tesla Powerwall, Fronius, and a built-in "
            "Demo simulator. Use solar_get_status for live readings, "
            "solar_forecast_overnight for battery survival predictions, "
            "solar_simulate_scenario for what-if modeling, solar_analyze_outages "
            "for historical outage analysis, and solar_set_backup_reserve / "
            "solar_set_operation_mode (default dry_run=True; live hardware writes "
            "require SOLAR_ALLOW_CONTROL=1 on the host) for inverter control."
        ),
        version=__version__,
    )

    # ── Discovery & Health Tools ──────────────────────────────────────

    @server.tool(
        name="solar_list_adapters",
        annotations=_LOCAL_READ_ONLY,
        description=(
            "List all supported home solar system adapters (Sol-Ark, Enphase, "
            "SolarEdge, Tesla Powerwall, Fronius, Demo), their capabilities, "
            "aliases, required configuration variables, and the currently active adapter."
        ),
    )
    def solar_list_adapters() -> dict[str, Any]:
        return {
            "active_adapter": _active_name(),
            "adapters": list_adapters(),
        }

    @server.tool(
        name="solar_get_system_info",
        annotations=_LOCAL_READ_ONLY,
        description=(
            "Get site metadata, inverter model, battery capacity (Wh), safety "
            "cutoff %, backup reserve %, operating mode, and supported capabilities."
        ),
    )
    def solar_get_system_info(adapter: str | None = None) -> dict[str, Any]:
        inst = _get_active_adapter(adapter)
        return inst.get_system_info().to_dict()

    @server.tool(
        name="solar_health_check",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Check live connectivity, authentication, latency, and SQLite database "
            "status for the configured (or specified) solar system adapter."
        ),
    )
    def solar_health_check(adapter: str | None = None) -> dict[str, Any]:
        canonical = _active_name(adapter)
        inst = get_adapter(canonical)
        health = inst.health_check()
        return {
            "adapter_health": health.to_dict(),
            "database": get_db_stats(),
        }

    # ── Live Telemetry Tools ──────────────────────────────────────────

    @server.tool(
        name="solar_get_status",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Get live solar & battery power flow (SOC%, PV watts, home load watts, "
            "battery charge/discharge watts, grid import/export watts), today's "
            "energy production totals, active situational alerts, and a real-time "
            "battery depletion forecast."
        ),
    )
    def solar_get_status(
        adapter: str | None = None,
        include_weather: bool = False,
    ) -> dict[str, Any]:
        inst = _get_active_adapter(adapter)
        flow = inst.get_power_flow()
        stats = inst.get_energy_stats()
        info = inst.get_system_info()

        weather = get_current_weather() if include_weather else None
        cloud_cover = float(weather["clouds"]) if weather else 50.0

        fc = forecast_battery(
            soc=flow.soc,
            load_power_w=flow.load_power,
            pv_power_w=flow.pv_power,
            battery_power_w=flow.battery_power,
            is_charging=flow.is_charging,
            battery_capacity_wh=info.battery_capacity_wh,
            cloud_cover=cloud_cover,
            safety_cutoff=info.safety_cutoff_pct,
        )

        situational = evaluate_situational_alerts(
            soc=flow.soc,
            load_power_w=flow.load_power,
            pv_power_w=flow.pv_power,
            is_charging=flow.is_charging,
            battery_capacity_wh=info.battery_capacity_wh,
            safety_cutoff=info.safety_cutoff_pct,
            grid_connected=flow.grid_connected,
            grid_power_w=flow.grid_power,
        )

        return {
            "simulated": info.adapter == "demo",
            "system": {
                "adapter": info.adapter,
                "display_name": info.display_name,
                "site_id": info.site_id,
                "connection_mode": info.connection_mode,
                "battery_capacity_wh": info.battery_capacity_wh,
                "safety_cutoff_pct": info.safety_cutoff_pct,
            },
            "power_flow": flow.to_dict(),
            "energy_stats": stats.to_dict(),
            "forecast": fc.to_dict(),
            "active_alerts": situational,
            "weather": weather,
        }

    # ── Forecasting & What-If Simulation Tools ────────────────────────

    @server.tool(
        name="solar_forecast_depletion",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Forecast real-time battery depletion until sunrise and usable morning "
            "solar. Uses live adapter telemetry by default, or accepts explicit "
            "soc / load_power_w / pv_power_w / cloud_cover overrides for modeling."
        ),
    )
    def solar_forecast_depletion(
        adapter: str | None = None,
        soc: float | None = None,
        load_power_w: float | None = None,
        pv_power_w: float | None = None,
        battery_power_w: float | None = None,
        is_charging: bool | None = None,
        cloud_cover: float = 50.0,
        battery_capacity_wh: float | None = None,
    ) -> dict[str, Any]:
        _validate_pct("soc", soc)
        _validate_pct("cloud_cover", cloud_cover)
        _validate_positive("battery_capacity_wh", battery_capacity_wh)

        inst = _get_active_adapter(adapter)
        info = inst.get_system_info()

        if soc is None or load_power_w is None or pv_power_w is None:
            flow = inst.get_power_flow()
            soc = flow.soc if soc is None else soc
            load_power_w = flow.load_power if load_power_w is None else load_power_w
            pv_power_w = flow.pv_power if pv_power_w is None else pv_power_w
            battery_power_w = (
                flow.battery_power if battery_power_w is None else battery_power_w
            )
            is_charging = flow.is_charging if is_charging is None else is_charging
        else:
            battery_power_w = 0.0 if battery_power_w is None else battery_power_w
            is_charging = False if is_charging is None else is_charging

        cap = battery_capacity_wh if battery_capacity_wh is not None else info.battery_capacity_wh
        fc = forecast_battery(
            soc=soc,
            load_power_w=max(0.0, load_power_w),
            pv_power_w=max(0.0, pv_power_w),
            battery_power_w=max(0.0, battery_power_w),
            is_charging=is_charging,
            battery_capacity_wh=cap,
            cloud_cover=cloud_cover,
            safety_cutoff=info.safety_cutoff_pct,
        )
        return {
            "adapter": info.adapter,
            "simulated": info.adapter == "demo",
            "inputs": {
                "soc": soc,
                "load_power_w": load_power_w,
                "pv_power_w": pv_power_w,
                "cloud_cover": cloud_cover,
                "battery_capacity_wh": cap,
            },
            "forecast": fc.to_dict(),
        }

    @server.tool(
        name="solar_forecast_overnight",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Predict whether the battery will survive overnight through usable "
            "morning solar, including estimated empty time, surplus/deficit Wh, "
            "risk level (ok/watch/warning/critical), and load-shedding advice."
        ),
    )
    def solar_forecast_overnight(
        adapter: str | None = None,
        current_soc: float | None = None,
        avg_overnight_load_w: float | None = None,
        tomorrow_cloud_pct: float | None = None,
        battery_capacity_wh: float | None = None,
    ) -> dict[str, Any]:
        _validate_pct("current_soc", current_soc)
        _validate_pct("tomorrow_cloud_pct", tomorrow_cloud_pct)
        _validate_positive("battery_capacity_wh", battery_capacity_wh)

        inst = _get_active_adapter(adapter)
        info = inst.get_system_info()

        if current_soc is None:
            current_soc = inst.get_power_flow().soc

        if avg_overnight_load_w is None:
            hist_load = get_average_nighttime_load(adapter=info.adapter)
            avg_overnight_load_w = hist_load if hist_load > 0 else 500.0

        if tomorrow_cloud_pct is None:
            tomorrow_cloud_pct = get_tomorrow_cloud_forecast()

        cap = battery_capacity_wh if battery_capacity_wh is not None else info.battery_capacity_wh
        overnight = forecast_overnight(
            current_soc=current_soc,
            avg_overnight_load_w=max(0.0, avg_overnight_load_w),
            tomorrow_cloud_pct=tomorrow_cloud_pct,
            battery_capacity_wh=cap,
            safety_cutoff=info.safety_cutoff_pct,
        )
        return overnight.to_dict()

    @server.tool(
        name="solar_simulate_scenario",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Run a what-if solar/battery simulation comparing baseline overnight "
            "survival against adding extra battery capacity (extra_capacity_wh, "
            "default 0), changing home load (load_delta_w, e.g. -200 to shed 200W), "
            "or changing tomorrow's cloud cover (tomorrow_cloud_pct vs baseline_cloud_pct)."
        ),
    )
    def solar_simulate_scenario(
        adapter: str | None = None,
        current_soc: float | None = None,
        avg_overnight_load_w: float | None = None,
        tomorrow_cloud_pct: float = 75.0,
        baseline_cloud_pct: float | None = None,
        extra_capacity_wh: float = 0.0,
        load_delta_w: float = 0.0,
        battery_capacity_wh: float | None = None,
    ) -> dict[str, Any]:
        _validate_pct("current_soc", current_soc)
        _validate_pct("tomorrow_cloud_pct", tomorrow_cloud_pct)
        _validate_pct("baseline_cloud_pct", baseline_cloud_pct)
        _validate_positive("battery_capacity_wh", battery_capacity_wh)

        inst = _get_active_adapter(adapter)
        info = inst.get_system_info()

        if current_soc is None:
            current_soc = inst.get_power_flow().soc
        if avg_overnight_load_w is None:
            hist_load = get_average_nighttime_load(adapter=info.adapter)
            avg_overnight_load_w = hist_load if hist_load > 0 else 500.0

        cap = battery_capacity_wh if battery_capacity_wh is not None else info.battery_capacity_wh
        result = simulate_scenario(
            current_soc=current_soc,
            avg_overnight_load_w=max(0.0, avg_overnight_load_w),
            tomorrow_cloud_pct=tomorrow_cloud_pct,
            baseline_cloud_pct=baseline_cloud_pct,
            extra_capacity_wh=extra_capacity_wh,
            load_delta_w=load_delta_w,
            battery_capacity_wh=cap,
            safety_cutoff=info.safety_cutoff_pct,
        )
        return result.to_dict()

    # ── Historical Telemetry & Analytics Tools ────────────────────────

    @server.tool(
        name="solar_get_readings",
        annotations=_LOCAL_READ_ONLY,
        description=(
            "Query stored historical solar telemetry readings from SQLite for the "
            "last N hours (1-8760, default 24h; up to 1000 rows)."
        ),
    )
    def solar_get_readings(
        hours: int = 24,
        limit: int = 100,
        adapter: str | None = None,
    ) -> dict[str, Any]:
        clamped_hours = max(1, min(int(hours), 8760))
        clamped_limit = max(1, min(int(limit), 1000))
        filter_adapter = resolve_adapter_name(adapter) if adapter else None
        rows = get_recent_readings(
            hours=clamped_hours, limit=clamped_limit, adapter=filter_adapter
        )
        return {
            "hours": clamped_hours,
            "limit": clamped_limit,
            "count": len(rows),
            "readings": rows,
        }

    @server.tool(
        name="solar_get_hourly_profile",
        annotations=_LOCAL_READ_ONLY,
        description=(
            "Get average and peak home electrical load by hour of day (0-23) "
            "over the past N days (1-365), plus peak demand statistics."
        ),
    )
    def solar_get_hourly_profile(
        days: int = 7, adapter: str | None = None
    ) -> dict[str, Any]:
        clamped_days = max(1, min(int(days), 365))
        filter_adapter = resolve_adapter_name(adapter) if adapter else None
        hourly = get_average_usage_by_hour(days=clamped_days, adapter=filter_adapter)
        peak = get_peak_usage(days=clamped_days, adapter=filter_adapter)
        return {
            "days": clamped_days,
            "peak_stats": peak,
            "hourly_usage": hourly,
        }

    @server.tool(
        name="solar_get_daily_summary",
        annotations=_LOCAL_READ_ONLY,
        description=(
            "Get daily solar generation, min/max battery SOC, average/peak load, "
            "and reading counts for a specific YYYY-MM-DD date or the last N days."
        ),
    )
    def solar_get_daily_summary(
        date: str | None = None,
        days: int = 7,
        adapter: str | None = None,
    ) -> dict[str, Any]:
        _validate_date("date", date)
        filter_adapter = resolve_adapter_name(adapter) if adapter else None
        if date:
            return get_daily_summary(date=date, adapter=filter_adapter)
        clamped_days = max(1, min(int(days), 365))
        return {
            "days": clamped_days,
            "today": get_daily_summary(adapter=filter_adapter),
            "recent_days": get_daily_summaries(days=clamped_days, adapter=filter_adapter),
        }

    @server.tool(
        name="solar_analyze_outages",
        annotations=_LOCAL_READ_ONLY,
        description=(
            "Analyze historical SQLite telemetry to detect all past battery cutoff "
            "events, back-predict evening-before SOC and load causes, and calculate "
            "recommended evening alert thresholds."
        ),
    )
    def solar_analyze_outages(
        safety_cutoff_pct: float | None = None,
        adapter: str | None = None,
    ) -> dict[str, Any]:
        _validate_pct("safety_cutoff_pct", safety_cutoff_pct)
        inst = _get_active_adapter(adapter)
        cutoff = (
            safety_cutoff_pct
            if safety_cutoff_pct is not None
            else inst.safety_cutoff_pct
        )
        filter_adapter = resolve_adapter_name(adapter) if adapter else None
        return get_analysis_report(safety_cutoff=cutoff, adapter=filter_adapter)

    @server.tool(
        name="solar_get_weather",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Get current local weather, sunrise/sunset, cloud cover %, tomorrow's "
            "daylight cloud forecast, and estimated solar production multiplier (0.2-1.0)."
        ),
    )
    def solar_get_weather() -> dict[str, Any]:
        current = get_current_weather()
        tomorrow_clouds = get_tomorrow_cloud_forecast()
        current_clouds = float(current["clouds"]) if current else 50.0
        return {
            "current": current,
            "current_solar_factor": round(estimate_solar_factor(current_clouds), 2),
            "tomorrow_cloud_pct": round(tomorrow_clouds, 1),
            "tomorrow_solar_factor": round(estimate_solar_factor(tomorrow_clouds), 2),
        }

    @server.tool(
        name="solar_get_alerts",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Retrieve recent alert history from SQLite and evaluate current live "
            "situational alert rules (dry-run, does not send external notifications)."
        ),
    )
    def solar_get_alerts(
        adapter: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        inst = _get_active_adapter(adapter)
        flow = inst.get_power_flow()
        info = inst.get_system_info()
        clamped_limit = max(1, min(int(limit), 100))
        active = evaluate_situational_alerts(
            soc=flow.soc,
            load_power_w=flow.load_power,
            pv_power_w=flow.pv_power,
            is_charging=flow.is_charging,
            battery_capacity_wh=info.battery_capacity_wh,
            safety_cutoff=info.safety_cutoff_pct,
            grid_connected=flow.grid_connected,
            grid_power_w=flow.grid_power,
        )
        return {
            "adapter": info.adapter,
            "active_conditions": active,
            "recent_alert_history": get_recent_alerts(limit=clamped_limit),
        }

    @server.tool(
        name="solar_backfill_history",
        annotations=_LOCAL_WRITE,
        description=(
            "Import historical interval telemetry from the active solar adapter "
            "into the local SQLite database for a YYYY-MM-DD date range."
        ),
    )
    def solar_backfill_history(
        start_date: str,
        end_date: str | None = None,
        adapter: str | None = None,
    ) -> dict[str, Any]:
        _validate_date("start_date", start_date)
        _validate_date("end_date", end_date)
        inst = _get_active_adapter(adapter)
        return run_backfill(
            start_date=start_date,
            end_date=end_date or datetime.now().strftime("%Y-%m-%d"),
            adapter=inst,
        )

    @server.tool(
        name="solar_get_irradiance_forecast",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Fetch zero-API-key hourly solar irradiance (GHI W/m²) and predicted "
            "PV power output (W & kWh) for the next 6-72 hours via Open-Meteo "
            "(with automatic clear-sky fallback when offline or coordinates unset)."
        ),
    )
    def solar_get_irradiance_forecast(
        latitude: float | None = None,
        longitude: float | None = None,
        array_peak_w: float | None = None,
        hours: int = 36,
    ) -> dict[str, Any]:
        _validate_positive("array_peak_w", array_peak_w)
        fc = get_irradiance_forecast(
            latitude=latitude,
            longitude=longitude,
            array_peak_w=array_peak_w,
            hours=hours,
        )
        return fc.to_dict()

    @server.tool(
        name="solar_surplus_advisor",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Compute real-time & battery-protected solar surplus, recommended "
            "240V EV charging amps, and whether appliances (EV, dryer, dishwasher, "
            "water heater, pool pump) or a custom wattage load can safely run now."
        ),
    )
    def solar_surplus_advisor(
        adapter: str | None = None,
        requested_load_w: float | None = None,
        requested_duration_h: float = 1.0,
        target_evening_soc_pct: float = 85.0,
        array_peak_w: float | None = None,
    ) -> dict[str, Any]:
        _validate_pct("target_evening_soc_pct", target_evening_soc_pct)
        _validate_positive("requested_load_w", requested_load_w)
        _validate_positive("requested_duration_h", requested_duration_h)
        _validate_positive("array_peak_w", array_peak_w)

        inst = _get_active_adapter(adapter)
        flow = inst.get_power_flow()
        info = inst.get_system_info()
        irr = get_irradiance_forecast(array_peak_w=array_peak_w, hours=24)
        return advise_solar_surplus(
            soc=flow.soc,
            pv_power_w=flow.pv_power,
            load_power_w=flow.load_power,
            battery_capacity_wh=info.battery_capacity_wh,
            target_evening_soc_pct=target_evening_soc_pct,
            safety_cutoff_pct=info.safety_cutoff_pct,
            requested_load_w=requested_load_w,
            requested_duration_h=requested_duration_h,
            irradiance=irr,
        )

    @server.tool(
        name="solar_plan_tou",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Generate a 24-hour Time-of-Use (TOU) tariff & battery schedule "
            "(grid-charge, peak-shave, self-consume, export) with recommended "
            "backup reserve % and estimated daily/annual cost savings."
        ),
    )
    def solar_plan_tou(
        adapter: str | None = None,
        off_peak_rate: float = 0.12,
        mid_peak_rate: float = 0.24,
        peak_rate: float = 0.45,
        export_rate: float = 0.08,
        peak_hours: list[int] | None = None,
        off_peak_hours: list[int] | None = None,
        array_peak_w: float | None = None,
    ) -> dict[str, Any]:
        _validate_positive("array_peak_w", array_peak_w)
        inst = _get_active_adapter(adapter)
        flow = inst.get_power_flow()
        info = inst.get_system_info()
        irr = get_irradiance_forecast(array_peak_w=array_peak_w, hours=24)
        hist_profile = get_hourly_load_profile(days=30, adapter=info.adapter)
        return plan_tou_schedule(
            current_soc=flow.soc,
            battery_capacity_wh=info.battery_capacity_wh,
            safety_cutoff_pct=info.safety_cutoff_pct,
            off_peak_rate=off_peak_rate,
            mid_peak_rate=mid_peak_rate,
            peak_rate=peak_rate,
            export_rate=export_rate,
            peak_hours=peak_hours,
            off_peak_hours=off_peak_hours,
            hourly_load_w=hist_profile if len(hist_profile) >= 12 else None,
            irradiance=irr,
        )

    @server.tool(
        name="solar_diagnose_system",
        annotations=_EXTERNAL_READ_ONLY,
        description=(
            "Run automated system health & fault diagnostics checking PV "
            "underperformance vs irradiance, thermal limits, stale telemetry, "
            "phantom overnight base loads, SOC sensor flatlines, and recurring cutoffs."
        ),
    )
    def solar_diagnose_system(
        adapter: str | None = None,
        array_peak_w: float | None = None,
    ) -> dict[str, Any]:
        _validate_positive("array_peak_w", array_peak_w)
        inst = _get_active_adapter(adapter)
        flow = inst.get_power_flow()
        info = inst.get_system_info()
        irr = get_irradiance_forecast(array_peak_w=array_peak_w, hours=12)
        return diagnose_system(flow=flow, info=info, irradiance=irr)

    # ── Safe Inverter & Battery Control Tools ─────────────────────────

    @server.tool(
        name="solar_set_backup_reserve",
        annotations=_CONTROL_WRITE,
        description=(
            "Set the battery backup reserve percentage (0-100) on adapters that "
            "support remote control (Sol-Ark, Tesla Powerwall Cloud, Demo). Defaults "
            "to dry_run=True; live hardware writes require SOLAR_ALLOW_CONTROL=1."
        ),
    )
    def solar_set_backup_reserve(
        reserve_pct: float,
        dry_run: bool = True,
        adapter: str | None = None,
    ) -> dict[str, Any]:
        _validate_pct("reserve_pct", reserve_pct)
        inst = _get_active_adapter(adapter)
        res = inst.set_backup_reserve(reserve_pct=reserve_pct, dry_run=dry_run)
        if not res.success:
            raise ValueError(redact_secrets(res.message))
        return res.to_dict()

    @server.tool(
        name="solar_set_operation_mode",
        annotations=_CONTROL_WRITE,
        description=(
            "Set inverter operating mode on supported adapters. Defaults to "
            "dry_run=True; live hardware writes require SOLAR_ALLOW_CONTROL=1."
        ),
    )
    def solar_set_operation_mode(
        mode: Literal[
            "self_consumption",
            "backup_only",
            "time_of_use",
            "grid_charge",
            "off_grid",
        ],
        dry_run: bool = True,
        adapter: str | None = None,
    ) -> dict[str, Any]:
        valid_modes = [m.value for m in InverterMode]
        if mode not in valid_modes:
            raise ValueError(f"Invalid mode '{mode}'. Valid modes: {valid_modes}")
        inst = _get_active_adapter(adapter)
        res = inst.set_operation_mode(mode=mode, dry_run=dry_run)
        if not res.success:
            raise ValueError(redact_secrets(res.message))
        return res.to_dict()

    # ── MCP Resources ─────────────────────────────────────────────────

    @server.resource(
        "solar://status/current",
        name="Current Solar Status",
        description="Live JSON telemetry snapshot and depletion forecast.",
        mime_type="application/json",
    )
    def resource_current_status() -> str:
        return _json_dumps(solar_get_status())

    @server.resource(
        "solar://adapters",
        name="Solar Adapter Catalog",
        description="Catalog of all registered home solar adapters and schemas.",
        mime_type="application/json",
    )
    def resource_adapters() -> str:
        return _json_dumps(solar_list_adapters())

    @server.resource(
        "solar://forecast/overnight",
        name="Overnight Battery Forecast",
        description="Overnight battery survival prediction and load recommendations.",
        mime_type="application/json",
    )
    def resource_overnight_forecast() -> str:
        return _json_dumps(solar_forecast_overnight())

    @server.resource(
        "solar://analytics/hourly-profile",
        name="Hourly Load Profile",
        description="30-day average and peak home power consumption by hour of day.",
        mime_type="application/json",
    )
    def resource_hourly_profile() -> str:
        return _json_dumps(solar_get_hourly_profile(days=30))

    @server.resource(
        "solar://analytics/outages",
        name="Outage Analysis Report",
        description="Historical battery outage events and safe evening SOC thresholds.",
        mime_type="application/json",
    )
    def resource_outages() -> str:
        return _json_dumps(solar_analyze_outages())

    @server.resource(
        "solar://analytics/diagnostics",
        name="System Health Diagnostics",
        description="Automated PV, battery, thermal, phantom-load, and sensor diagnostics.",
        mime_type="application/json",
    )
    def resource_diagnostics() -> str:
        return _json_dumps(solar_diagnose_system())

    # ── MCP Prompts (Slash-Command Workflows) ─────────────────────────

    @server.prompt(
        name="solar_morning_briefing",
        description="Morning solar & battery health briefing with today's production outlook.",
    )
    def prompt_morning_briefing() -> str:
        return (
            "Generate a concise morning home solar & battery briefing:\n"
            "1. Call `solar_get_status` and `solar_get_weather`.\n"
            "2. Report current SOC%, PV generation, home load, and whether the battery is charging.\n"
            "3. Summarize today's cloud cover & solar factor, noting any active alerts.\n"
            "4. Give 2-3 practical tips on when to run high-draw appliances (laundry, dishwasher, EV) today."
        )

    @server.prompt(
        name="solar_evening_check",
        description="Evening overnight battery survival audit and load-shedding plan.",
    )
    def prompt_evening_check() -> str:
        return (
            "Perform an evening overnight survival audit for this home solar system:\n"
            "1. Call `solar_get_status` and `solar_forecast_overnight`.\n"
            "2. Report current SOC%, projected morning SOC, estimated empty time, and risk level.\n"
            "3. If risk is watch/warning/critical, call `solar_simulate_scenario` with load_delta_w=-150 and -300 "
            "to quantify exact wattage reductions needed to survive until usable morning solar.\n"
            "4. Present a clear action plan for tonight."
        )

    @server.prompt(
        name="solar_outage_postmortem",
        description="Analyze historical battery outages and simulate capacity upgrades.",
    )
    def prompt_outage_postmortem() -> str:
        return (
            "Conduct a solar battery outage postmortem and capacity sizing study:\n"
            "1. Call `solar_analyze_outages` and `solar_get_system_info`.\n"
            "2. Summarize all detected outages, evening-before SOC patterns, and recommended 6pm alert thresholds.\n"
            "3. Run `solar_simulate_scenario` with extra_capacity_wh=5000 and 10000 under cloudy conditions (85% clouds).\n"
            "4. Recommend whether load shifting or additional battery capacity is the better investment."
        )

    @server.prompt(
        name="solar_optimize_loads",
        description="Analyze hourly consumption patterns to maximize solar self-consumption.",
    )
    def prompt_optimize_loads() -> str:
        return (
            "Analyze home load timing to optimize solar self-consumption and battery longevity:\n"
            "1. Call `solar_get_hourly_profile` (days=30), `solar_get_daily_summary`, and `solar_get_status`.\n"
            "2. Identify peak load hours occurring after sunset or before 9am.\n"
            "3. Recommend concrete schedule shifts into peak solar production windows (10am-3pm) and quantify overnight Wh savings."
        )

    @server.prompt(
        name="solar_surplus_check",
        description="Check live solar surplus for EV charging and high-draw appliances.",
    )
    def prompt_surplus_check() -> str:
        return (
            "Check whether we can run EV charging or high-draw home appliances on free solar surplus:\n"
            "1. Call `solar_surplus_advisor` and `solar_get_irradiance_forecast`.\n"
            "2. Report instant surplus W, battery-protected usable surplus W, and recommended 240V EV charging amps.\n"
            "3. List which appliances can run now on pure solar vs which should wait for the peak PV window."
        )

    @server.prompt(
        name="solar_tou_plan",
        description="Build a 24-hour Time-of-Use battery charging and peak-shaving plan.",
    )
    def prompt_tou_plan() -> str:
        return (
            "Create a 24-hour Time-of-Use (TOU) battery optimization plan:\n"
            "1. Call `solar_plan_tou` and `solar_get_system_info`.\n"
            "2. Summarize baseline vs optimized 24h & annual cost savings, off-peak grid-charge hours, and recommended backup reserve %.\n"
            "3. If the adapter supports reserve/mode control, offer to preview the change in dry-run mode."
        )

    return server


def main(argv: list[str] | None = None) -> None:
    load_env()
    parser = argparse.ArgumentParser(
        description="Run the Solar Monitor MCP server (stdio or streamable-http)."
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="MCP transport protocol (default: stdio)",
    )
    parser.add_argument(
        "--adapter",
        default=None,
        help="Solar adapter override (solark, enphase, solaredge, tesla, fronius, demo)",
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="HTTP bind host (default: 127.0.0.1)"
    )
    parser.add_argument("--port", type=int, default=8078, help="HTTP bind port")
    args = parser.parse_args(argv)

    server = create_mcp_server(default_adapter=args.adapter)
    if args.transport == "stdio":
        server.run(transport="stdio")
    else:
        server.run(transport="streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
