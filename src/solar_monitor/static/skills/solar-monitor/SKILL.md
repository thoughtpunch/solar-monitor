---
name: solar-monitor
description: >-
  Interact with home solar & battery monitoring systems (Sol-Ark, Enphase,
  SolarEdge, Tesla Powerwall, Fronius, and Demo simulator) via the Solar Monitor
  MCP server and CLI. Use for live telemetry, overnight battery depletion
  forecasting, outage postmortems, what-if simulations, load optimization,
  historical backfill, and safe dry-run-first inverter control.
---

# Solar Monitor Agent Skill

Use this skill whenever the user asks about their home solar production, battery
state of charge (SOC), overnight survival forecasts, power outages, load shifting,
capacity expansion modeling, or inverter backup reserve / operating mode control.

## Available MCP Tools (`solar-monitor`)

- **Discovery, Health & Diagnostics**: `solar_list_adapters`, `solar_get_system_info`, `solar_health_check`, `solar_diagnose_system`
- **Live Telemetry & Irradiance**: `solar_get_status`, `solar_get_weather`, `solar_get_alerts`, `solar_get_irradiance_forecast`
- **Forecast, Surplus & TOU Planning**: `solar_forecast_depletion`, `solar_forecast_overnight`, `solar_simulate_scenario`, `solar_surplus_advisor`, `solar_plan_tou`
- **Historical Analytics**: `solar_get_readings`, `solar_get_hourly_profile`, `solar_get_daily_summary`, `solar_analyze_outages`, `solar_backfill_history`
- **Safe Inverter Control**: `solar_set_backup_reserve`, `solar_set_operation_mode` (ALWAYS defaults to `dry_run=True`; live hardware requires `SOLAR_ALLOW_CONTROL=1`)

## Standard Workflows

### 1. Live Solar Check
Call `solar_get_status(include_weather=True)`. Report SOC%, PV watts, home load watts,
battery charge/discharge rate, grid import/export, today's kWh, active alerts, and risk level.

### 2. Overnight Survival Audit
Call `solar_forecast_overnight()`. If `will_survive` is `False` or `risk_level` is
`watch`/`warning`/`critical`, call `solar_simulate_scenario(load_delta_w=-200)` to provide
concrete wattage-shedding recommendations.

### 3. Inverter Control Safety Rule
NEVER invoke `solar_set_backup_reserve` or `solar_set_operation_mode` with `dry_run=False`
unless the user has explicitly asked to apply the change to live hardware. Always preview
with `dry_run=True` first and confirm `previous_value -> new_value`.
