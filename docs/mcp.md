# Model Context Protocol (MCP) Reference

Solar Monitor provides a full-featured MCP server (`solar-monitor-mcp`) giving AI agents structured, safe, real-time and historical interaction with any supported home solar system.

## Transports

```bash
# 1. Local stdio transport (Claude Code, Codex, Antigravity, Cursor, Claude Desktop)
solar-monitor-mcp
solar-monitor-mcp --adapter demo

# 2. Streamable HTTP transport (loopback default; place behind TLS/auth for remote access)
solar-monitor-mcp --transport streamable-http --host 127.0.0.1 --port 8078
```

## Client Setup

Generate exact configs for your local installation:

```bash
solar-monitor mcp-config --client all
```

### Claude Code
Project-scoped `.mcp.json` is included at the repo root, or register globally with `--scope user`:

```bash
claude mcp add -s user solar-monitor -- /path/to/solar-monitor/venv/bin/solar-monitor-mcp
claude mcp list
```

### OpenAI Codex
Register with `codex mcp add` or add to `~/.codex/config.toml`:

```bash
codex mcp add solar-monitor -- /path/to/solar-monitor/venv/bin/solar-monitor-mcp
codex mcp list
```

```toml
[mcp_servers.solar-monitor]
command = "/path/to/solar-monitor/venv/bin/solar-monitor-mcp"
args = []
```

### Antigravity (AGY)
Register with `agy mcp add` or add to `~/.gemini/config/mcp_config.json`:

```bash
agy mcp add solar-monitor /path/to/solar-monitor/venv/bin/solar-monitor-mcp
agy mcp list
```

```json
{
  "mcpServers": {
    "solar-monitor": {
      "command": "/path/to/solar-monitor/venv/bin/solar-monitor-mcp",
      "args": []
    }
  }
}
```

### Hermes Agent (Nous Research)
Generate exact YAML with `solar-monitor mcp-config --client hermes`, or add directly to `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  solar-monitor:
    command: "/path/to/solar-monitor/venv/bin/solar-monitor-mcp"
    args: []
    trust: "full" # or "untrusted" to prompt before every tool call

skills:
  external_dirs:
    - "/path/to/solar-monitor/.agents/skills"
```

---

## MCP Tools (20)

| Tool | Parameters | Annotations | Description |
|------|------------|-------------|-------------|
| `solar_list_adapters` | *(none)* | read-only, local | Lists all 9 built-in adapters (+ plugins), capabilities, aliases, config schemas, and active adapter. |
| `solar_get_system_info` | `adapter?` | read-only, local | Returns inverter model, site ID, battery capacity Wh, safety cutoff %, backup reserve %, mode, and capabilities. |
| `solar_health_check` | `adapter?` | read-only, open-world | Live connectivity, auth check, latency (ms), and SQLite database statistics. |
| `solar_get_status` | `adapter?`, `include_weather=false` | read-only, open-world | Live power flow, energy totals, realtime depletion forecast, active situational alerts, and optional weather. |
| `solar_forecast_depletion` | `adapter?`, `soc?`, `load_power_w?`, `pv_power_w?`, `battery_power_w?`, `is_charging?`, `cloud_cover=50`, `battery_capacity_wh?` | read-only, open-world | Real-time depletion forecast until sunrise & usable solar using live data or custom overrides. |
| `solar_forecast_overnight` | `adapter?`, `current_soc?`, `avg_overnight_load_w?`, `tomorrow_cloud_pct?`, `battery_capacity_wh?` | read-only, open-world | Full overnight survival forecast (including post-midnight support), surplus/deficit Wh, estimated empty time, risk level, and advice. |
| `solar_simulate_scenario` | `adapter?`, `current_soc?`, `avg_overnight_load_w?`, `tomorrow_cloud_pct=75`, `baseline_cloud_pct?`, `extra_capacity_wh=0`, `load_delta_w=0`, `battery_capacity_wh?` | read-only, open-world | Side-by-side baseline vs what-if simulation for adding battery capacity, shedding load, or stormy weather. |
| `solar_get_readings` | `hours=24`, `limit=100`, `adapter?` | read-only, local | Queries recent stored readings from SQLite (clamped to `1..8760` hours, `1..1000` rows). |
| `solar_get_hourly_profile` | `days=7`, `adapter?` | read-only, local | Average and peak home consumption by hour of day (0–23) plus peak stats. |
| `solar_get_daily_summary` | `date?`, `days=7`, `adapter?` | read-only, local | Daily generation, min/max SOC, average/peak load for a YYYY-MM-DD date or recent N days. |
| `solar_analyze_outages` | `safety_cutoff_pct?`, `adapter?` | read-only, local | Detects all past cutoff events, back-predicts evening SOC/load causes, and calculates safe 6pm alert threshold. |
| `solar_get_weather` | *(none)* | read-only, open-world | Current weather, sunrise/sunset, cloud cover %, tomorrow's daylight clouds, and solar production multiplier. |
| `solar_get_irradiance_forecast` | `hours=24`, `array_peak_w=6500` | read-only, open-world | Zero-API-key Open-Meteo hourly solar irradiance (GHI W/m²) & thermal-derated PV yield forecast. |
| `solar_surplus_advisor` | `adapter?`, `requested_load_w?`, `ev_voltage=240`, `battery_priority_soc=85` | read-only, open-world | evcc-inspired real-time solar surplus advisor: usable surplus W, recommended 240V EV charging Amps, and verdicts for 9 appliances + custom wattage. |
| `solar_plan_tou` | `adapter?`, `off_peak_rate=0.12`, `mid_peak_rate=0.24`, `peak_rate=0.45`, `export_rate=0.08`, `peak_hours?`, `off_peak_hours?`, `array_peak_w=6500` | read-only, open-world | EMHASS/Predbat-inspired 24-hour Time-of-Use tariff & battery schedule planner with guaranteed non-negative savings vs baseline self-consumption. |
| `solar_diagnose_system` | `adapter?`, `array_peak_w=6500` | read-only, open-world | Automated system health score (0–100) & anomaly detector: PV underperformance, phantom night loads, battery/inverter thermals, stale telemetry, SOC flatlines, recurring cutoffs. |
| `solar_get_alerts` | `adapter?`, `limit=20` | read-only, open-world | Dry-run evaluation of live situational alert rules + recent stored alert log. |
| `solar_backfill_history` | `start_date`, `end_date?`, `adapter?` | local DB write, open-world | Imports historical interval telemetry from the adapter into SQLite and recomputes daily summaries. |
| `solar_set_backup_reserve` | `reserve_pct`, `dry_run=true`, `adapter?` | destructive, open-world | Adjusts minimum battery backup reserve (0–100%). **Dry-run by default; live hardware requires `SOLAR_ALLOW_CONTROL=1`.** |
| `solar_set_operation_mode` | `mode`, `dry_run=true`, `adapter?` | destructive, open-world | Switches inverter mode on supported adapters. **Dry-run by default; live hardware requires `SOLAR_ALLOW_CONTROL=1`.** |

### Example Tool Response (`solar_get_status`)

```json
{
  "simulated": true,
  "system": {
    "adapter": "demo",
    "display_name": "Demo Simulator (Built-in Virtual Solar System)",
    "site_id": "demo-home-01",
    "connection_mode": "simulated",
    "battery_capacity_wh": 15000.0,
    "safety_cutoff_pct": 20.0
  },
  "power_flow": {
    "soc": 78.4,
    "pv_power": 4210.0,
    "load_power": 640.0,
    "battery_power": 3570.0,
    "grid_power": 0.0,
    "is_charging": true,
    "grid_connected": true
  },
  "energy_stats": {
    "etoday": 21.8,
    "emonth": 312.5,
    "eyear": 5420.0,
    "etotal": 16120.0
  },
  "forecast": {
    "risk_level": "ok",
    "will_deplete": false,
    "estimated_soc_at_usable": 58.2
  },
  "active_alerts": []
}
```

---

## MCP Resources (6)

| URI | Description |
|-----|-------------|
| `solar://status/current` | Live JSON snapshot of power flow, energy stats, and forecast |
| `solar://adapters` | Complete registered adapter catalog & schemas |
| `solar://forecast/overnight` | Current overnight survival forecast JSON |
| `solar://analytics/hourly-profile` | 30-day hourly home consumption profile JSON |
| `solar://analytics/outages` | Historical outage analysis & threshold report JSON |
| `solar://analytics/diagnostics` | Automated system health score & fault diagnostics report JSON |

---

## MCP Prompts (6)

| Prompt | Purpose |
|--------|---------|
| `solar_morning_briefing` | Morning battery/PV check, weather solar factor, and daytime appliance scheduling |
| `solar_evening_check` | Overnight survival audit + quantified wattage-shedding targets if at risk |
| `solar_outage_postmortem` | Historical outage root-cause analysis + 5kWh/10kWh battery upgrade simulation |
| `solar_optimize_loads` | 30-day hourly load analysis to shift heavy evening/night loads into peak solar hours |
| `solar_surplus_check` | Real-time EV charging amps & appliance solar-surplus scheduling check |
| `solar_tou_plan` | 24-hour Time-of-Use arbitrage schedule, savings audit, and safe dry-run reserve preview |

---

## Safety Guarantees

All hardware-mutating tools (`solar_set_backup_reserve` and `solar_set_operation_mode`) enforce two independent safety layers:
1. `dry_run=True` is the default argument so agents always preview changes first.
2. Live hardware writes (`dry_run=False`) require `SOLAR_ALLOW_CONTROL=1` in the host environment; otherwise the server rejects the call with an MCP tool error (`isError: true`).
