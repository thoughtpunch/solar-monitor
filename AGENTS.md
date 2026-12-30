# AGENTS.md — Solar Monitor

**Solar Monitor** is a universal, AI-ready home solar and battery monitoring platform. Originally built for off-grid Sol-Ark systems, it supports the **top 5 home solar ecosystems** (**Sol-Ark**, **Enphase**, **SolarEdge**, **Tesla Powerwall**, **Fronius**) plus local-protocol adapters and a zero-config **Demo** physics simulator, exposing telemetry, forecasting, simulation, analytics, and safe dry-run-first control over the **Model Context Protocol (MCP)**.

## Quick Commands

```bash
# Setup environment
uv venv --python 3.12 venv && uv pip install --python venv/bin/python -e ".[dev]"

# Run full test suite with coverage
venv/bin/pytest --cov=solar_monitor --cov-report=term-missing

# Lint & format check
venv/bin/ruff check src tests

# CLI smoke checks (zero credentials required with demo adapter)
venv/bin/solar-monitor adapters
venv/bin/solar-monitor status --adapter demo
venv/bin/solar-monitor forecast --overnight --adapter demo

# Run MCP server (stdio)
venv/bin/solar-monitor-mcp --adapter demo

# Run MCP server (Streamable HTTP)
venv/bin/solar-monitor-mcp --transport streamable-http --port 8078

# Run Web dashboard (port 8077, serves /robots.txt + /api/*)
venv/bin/solar-monitor web

# Generate MCP configs for supported AI clients (Codex, AGY, Hermes, Cursor)
venv/bin/solar-monitor mcp-config --client all
```

## Supported Adapters

| Adapter | Platforms | API Modes | Remote Control |
|---------|-----------|-----------|----------------|
| `solark` | Sol-Ark, Deye, Sunsynk | Cloud (MySolArk) | Backup reserve & mode |
| `enphase` | Enphase IQ Microinverters & IQ Battery | Local IQ Gateway + Enlighten v4 | Read-only |
| `solaredge` | SolarEdge Home Hub / Energy Bank | Cloud Monitoring API | Read-only |
| `tesla` | Tesla Powerwall 2/3 & Tesla Solar | Cloud Fleet API + Local Gateway | Backup reserve & mode |
| `fronius` | Fronius GEN24 / Symo / Primo + BYD | Local Solar API v1 + Solar.web | Read-only |
| `demo` | Built-in physics simulator | Simulated (zero credentials) | Backup reserve & mode |

## Agent Skills & Workflows (`.agents/skills/`)

- `solar-status` — Live SOC, power flows, weather, active alerts, realtime forecast
- `solar-forecast` — Overnight survival forecast & wattage-shedding plan
- `solar-outages` — Historical outage root-cause postmortem & safe 6pm threshold
- `solar-optimize` — 30-day hourly consumption audit & peak-PV load-shifting plan
- `solar-simulate` — What-if simulation (+kWh battery, -W load, cloud cover)
- `solar-control` — Dry-run-first inverter backup reserve & mode control
- `solar-surplus` — EV charging Amps & appliance surplus feasibility advisor
- `solar-tou` — 24-hour Time-of-Use battery charging & peak-shaving schedule
- `solar-diagnose` — Automated PV underperformance, phantom-load & sensor fault diagnostics
- `solar-monitor` — Comprehensive Solar Monitor MCP workflow skill

## Architecture

- `src/solar_monitor/models.py` — Normalized telemetry, energy, system, control, and health models
- `src/solar_monitor/adapters/` — Pluggable adapter architecture (`BaseSolarAdapter`, `registry.py`, `solark.py`, `enphase.py`, `solaredge.py`, `tesla.py`, `fronius.py`, `demo.py`)
- `src/solar_monitor/mcp_server.py` — Full MCP server (20 tools, 6 resources, 6 prompts; stdio + Streamable HTTP)
- `src/solar_monitor/forecast.py` — Hourly-profile battery depletion forecasting + what-if scenario simulator
- `src/solar_monitor/database.py` — SQLite WAL storage and analytics queries
- `src/solar_monitor/alerts.py` — Multi-channel alerting (macOS, ntfy, iMessage, WhatsApp) + dry-run evaluator
- `src/solar_monitor/analyze.py` — Historical outage detection, back-prediction, and threshold analysis
- `src/solar_monitor/backfill.py` — Universal historical backfill across adapters
- `src/solar_monitor/web.py` — Web dashboard, REST API, and `/robots.txt`
- `src/solar_monitor/cli.py` — Unified `solar-monitor` CLI

## Conventions & Safety

1. **Adapter normalization**: `pv_power >= 0`, `load_power >= 0`, `battery_power >= 0` + `is_charging: bool`, `grid_power > 0` for import and `< 0` for export.
2. **Dry-run by default**: All write control operations (`set_backup_reserve`, `set_operation_mode`) default to `dry_run=True`. Never pass `dry_run=False` to live hardware without explicit user confirmation.
3. **Never commit secrets**: `.env`, API tokens, and `solar_monitor.db` are gitignored.
4. **Testing**: All new adapters, tools, and analytics must include unit and integration tests under `tests/`.
