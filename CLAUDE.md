# CLAUDE.md — Solar Monitor

## Project Overview

**Solar Monitor** is a universal, AI-ready home solar and battery monitoring platform. Originally built for off-grid Sol-Ark systems, it now supports the **top 5 home solar ecosystems** via a clean pluggable adapter architecture plus a zero-config **Demo simulator**, and exposes full telemetry, forecasting, simulation, analytics, and safe dry-run-first control over the **Model Context Protocol (MCP)**.

## Supported Adapters

| Adapter | Platforms | API Modes | Remote Control |
|---------|-----------|-----------|----------------|
| `solark` | Sol-Ark, Deye, Sunsynk | Cloud (MySolArk) | Backup reserve & mode |
| `enphase` | Enphase IQ Microinverters & IQ Battery | Local IQ Gateway + Enlighten v4 | Read-only |
| `solaredge` | SolarEdge Home Hub / Energy Bank | Cloud Monitoring API | Read-only |
| `tesla` | Tesla Powerwall 2/3 & Tesla Solar | Cloud Fleet API + Local Gateway | Backup reserve & mode |
| `fronius` | Fronius GEN24 / Symo / Primo + BYD | Local Solar API v1 + Solar.web | Read-only |
| `demo` | Built-in physics simulator | Simulated (zero credentials) | Backup reserve & mode |

## Slash Commands (`.claude/commands/`)

- `/solar-status [adapter]` — Live SOC, power flows, weather, active alerts, realtime forecast
- `/solar-forecast [adapter|clouds]` — Overnight survival forecast & wattage-shedding plan
- `/solar-outages [cutoff]` — Historical outage root-cause postmortem & safe 6pm threshold
- `/solar-optimize [days]` — 30-day hourly consumption audit & peak-PV load-shifting plan
- `/solar-simulate <params>` — What-if simulation (+kWh battery, -W load, cloud cover)
- `/solar-control <reserve|mode>` — Dry-run-first inverter backup reserve & mode control

## Development Commands

- Setup: `uv venv --python 3.12 venv && uv pip install --python venv/bin/python -e ".[dev]"`
- Tests + coverage: `venv/bin/pytest --cov=solar_monitor --cov-report=term-missing`
- Lint: `venv/bin/ruff check src tests`
- CLI: `venv/bin/solar-monitor status --adapter demo`
- MCP server (stdio): `venv/bin/solar-monitor-mcp`
- MCP server (HTTP): `venv/bin/solar-monitor-mcp --transport streamable-http --port 8078`
- Web dashboard: `venv/bin/solar-monitor web` (port 8077, serves `/robots.txt` + `/api/*`)
