# Changelog

All notable changes to **Solar Monitor** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-08

### Added
- **Direct Local Hardware & Bridge Adapters (Zero Cloud, Zero Added Dependencies):**
  - **SunSpec / Modbus TCP Adapter** (`modbus`, aliases: `sunspec`, `modbus-tcp`, `deye-modbus`, `solark-modbus`) — pure-Python Modbus TCP FC03 register reader with profiles for `solark_deye` (including PV1/PV2/PV3, battery & DC-DC heatsink temperatures, grid frequency, daily load/charge/discharge/grid kWh, and 64-bit **F1–F64 Sol-Ark fault word decoding**), `sunspec`, `victron`, and `solaredge`.
  - **Home Assistant Bridge Adapter** (`homeassistant`, aliases: `ha`, `hass`) — local REST API sensor bridge with automatic unit scaling (`kW`→`W`, `Wh`→`kWh`) and historical period backfill.
  - **MQTT / SolarAssistant Bridge Adapter** (`mqtt`, aliases: `solar-assistant`, `venus-mqtt`) — pure-Python MQTT v3.1.1 local broker snapshot client for SolarAssistant, Monitor-My-Solar, and Venus OS.
- **Deep Sol-Ark Cloud Telemetry Enrichment (`src/solar_monitor/adapters/solark.py`):**
  - Auto-discovers inverter serial numbers via `/api/v1/plant/{id}/inverters` without requiring manual `SOLARK_INVERTER_SN` setup.
  - Enriches live telemetry with BMS battery temperature & voltage, accurate off-grid/grid-connected detection, per-MPPT string voltage/current/power, split-phase L1/L2 AC output, daily load/battery charge/discharge/grid import/export kWh, self-consumption %, firmware versions, and live operating mode & backup reserve %.
- **Zero-Key Solar Irradiance Forecasting** (`src/solar_monitor/irradiance.py`):
  - Fetches hourly GHI (`shortwave_radiation`), cloud cover, and temperature from Open-Meteo (zero API key required) with thermal derating to predict hourly PV output (W) and daily yield (kWh), plus clear-sky fallback.
- **Solar Surplus & EV / Appliance Advisor** (`src/solar_monitor/advisor.py`):
  - Inspired by `evcc`: computes instant and battery-protected usable surplus, recommended 240V EV charging Amps, and RUN NOW vs DEFER verdicts across 9 household appliances or custom wattage loads.
- **24-Hour Time-of-Use (TOU) Tariff & Battery Planner** (`src/solar_monitor/tou.py`):
  - Inspired by `EMHASS` & `Predbat`: pure-Python 24h tariff optimizer calculating off-peak grid-charge windows, peak-shaving discharge schedules, recommended backup reserve %, and guaranteed non-negative daily/annual savings vs baseline self-consumption.
- **Automated System Health & Fault Diagnostics** (`src/solar_monitor/diagnostics.py`):
  - Inspired by `solarnetwork-mcp` & `Sunalyzer`: scores system health (0–100) and flags PV underperformance vs irradiance, thermal limits, stale telemetry, phantom overnight base loads, SOC sensor flatlines, and recurring cutoff events.
- **Expanded MCP, CLI, Slash Commands, Contributing Guide & Animated SVG Dashboard:**
  - 4 new MCP tools (`solar_get_irradiance_forecast`, `solar_surplus_advisor`, `solar_plan_tou`, `solar_diagnose_system` — **20 tools total**), 1 new MCP resource (`solar://analytics/diagnostics`), and 2 new MCP prompts (`solar_surplus_check`, `solar_tou_plan`).
  - 4 new CLI commands (`irradiance`, `surplus`, `tou`, `diagnose`), 3 new slash commands (`/solar-surplus`, `/solar-tou`, `/solar-diagnose`), 4 new REST API endpoints (`/api/irradiance`, `/api/surplus`, `/api/tou`, `/api/diagnostics`), an animated SVG live energy-flow card in `web/index.html`, and an expanded `CONTRIBUTING.md`.

## [0.1.0] - 2026-12-08

### Added
- **Universal Home Solar Adapter Architecture** (`src/solar_monitor/adapters/`):
  - `BaseSolarAdapter` interface with normalized `PowerFlow`, `EnergyStats`, `SystemInfo`, `HistoricalPoint`, `ControlActionResult`, and `HealthStatus` models (`src/solar_monitor/models.py`).
  - **Sol-Ark Adapter** (`solark`, aliases: `sol-ark`, `mysolark`): MySolArk Cloud OAuth2 API with automatic 401 token refresh, 5-minute historical backfill, and opt-in dry-run-first inverter control.
  - **Enphase Adapter** (`enphase`, aliases: `envoy`, `enlighten`): Local IQ Gateway (Envoy) LAN API (including IQ Battery Ensemble SOC) + Enlighten Cloud API v4.
  - **SolarEdge Adapter** (`solaredge`, alias: `solar-edge`): SolarEdge Monitoring API real-time power flow, overview energy totals, and 15-minute historical power backfill.
  - **Tesla Powerwall & Solar Adapter** (`tesla`, aliases: `powerwall`, `tesla-powerwall`): Tesla Fleet Cloud API (with opt-in backup reserve & operating mode control) + Local Powerwall Gateway LAN API.
  - **Fronius Adapter** (`fronius`, aliases: `gen24`, `solarweb`): Local Fronius Solar API v1 (GEN24, Symo, Primo + BYD storage) + Solar.web Cloud Query API.
  - **Demo Physics Simulator Adapter** (`demo`, aliases: `mock`, `simulator`, `sim`): Zero-credential smooth diurnal solar/battery simulator with 5 scenarios, backfill synthesis, and stateful control.
  - Adapter registry (`registry.py`) with environment auto-detection and third-party Python entry-point plugin discovery (`solar_monitor.adapters`).
- **Full Model Context Protocol (MCP) Server** (`src/solar_monitor/mcp_server.py`, `solar-monitor-mcp`):
  - **16 MCP Tools** with accurate `ToolAnnotations` (`readOnlyHint`, `destructiveHint`, `openWorldHint`), strict input validation, and wire-level error signaling.
  - **5 MCP Resources** (`solar://status/current`, `solar://adapters`, `solar://forecast/overnight`, `solar://analytics/hourly-profile`, `solar://analytics/outages`).
  - **4 MCP Prompts** (`solar_morning_briefing`, `solar_evening_check`, `solar_outage_postmortem`, `solar_optimize_loads`).
  - Supports **stdio** and **Streamable HTTP** transports.
- **Slash Commands & Multi-Agent Integrations**:
  - Claude Code `.mcp.json` and 6 slash commands in `.claude/commands/` (`/solar-status`, `/solar-forecast`, `/solar-outages`, `/solar-optimize`, `/solar-simulate`, `/solar-control`).
  - Antigravity (AGY) `.agents/` workspace skill, rules, and plugin manifest + `GEMINI.md`.
  - Universal `AGENTS.md` for OpenAI Codex and other coding agents.
- **Forecasting, Simulation, Analytics & Dashboard**:
  - Hourly-profile real-time & overnight battery depletion forecasting (including post-midnight support) + `simulate_scenario` what-if engine.
  - Cadence-agnostic SQLite WAL storage, historical backfill, and outage postmortem analyzer.
  - Multi-channel alerting (macOS notifications, ntfy.sh, iMessage, WhatsApp) with per-severity escalation cooldowns and grid-tied awareness.
  - Localhost-bound (`127.0.0.1`) threaded Vue 3 + Chart.js dashboard, REST API, and bundled `robots.txt` (`Disallow: /`).
  - Unified `solar-monitor` CLI, custom header banner, `ROADMAP.md`, monthly Dependabot config, and GitHub Actions CI.
