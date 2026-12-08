# Changelog

All notable changes to **Solar Monitor** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
