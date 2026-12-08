# AGENTS.md — Solar Monitor

Universal AI-ready home solar & battery monitoring platform supporting the top 5 home solar ecosystems (**Sol-Ark**, **Enphase**, **SolarEdge**, **Tesla Powerwall**, **Fronius**) plus a built-in **Demo** simulator, with a full Model Context Protocol (MCP) server.

## Quick Commands

```bash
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

# Generate MCP configs for Claude, Codex, AGY, Cursor
venv/bin/solar-monitor mcp-config --client all
```

## Architecture

- `src/solar_monitor/models.py` — Normalized telemetry, energy, system, control, and health models
- `src/solar_monitor/adapters/` — Pluggable adapter architecture (`BaseSolarAdapter`, `registry.py`, `solark.py`, `enphase.py`, `solaredge.py`, `tesla.py`, `fronius.py`, `demo.py`)
- `src/solar_monitor/mcp_server.py` — Full MCP server (16 tools, 5 resources, 4 prompts; stdio + Streamable HTTP)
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
