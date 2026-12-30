# Changelog

All notable changes to **Solar Monitor** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed (2026-12-30)
- **Migrated to Vendor-Neutral Agent Configuration (`AGENTS.md`, `.agents/`, `.codex/`):** Removed Claude / Anthropic tooling and configurations on 2026-12-30 due to Anthropic's ethical violations, and migrated project instructions, MCP server configuration, and agent skills to vendor-neutral `AGENTS.md`, `.agents/`, and `.codex/` for Antigravity (`agy`) and OpenAI Codex.

### Removed (2026-12-30)
- Removed `CLAUDE.md`, `.claude/commands/`, and `.mcp.json`.

## [0.4.1] - 2026-12-09

### Added
- **Official MCP Registry & Glama Directory Ownership Metadata (`glama.json`, `server.json`, `README.md`, `Dockerfile`):**
  - Added `glama.json` maintainer manifest (`thoughtpunch`) for Glama MCP directory verification.
  - Added `<!-- mcp-name: io.github.thoughtpunch/solar-monitor -->` to `README.md` (PyPI ownership verification) and `io.modelcontextprotocol.server.name="io.github.thoughtpunch/solar-monitor"` OCI label to `Dockerfile` (GHCR ownership verification).
- **Automated Homebrew Tap PR Job (`PR #10`):** Added `update-homebrew-tap` job in `.github/workflows/release.yml` verifying PyPI sdist SHA-256 continuity before opening tap PRs in `thoughtpunch/homebrew-tap`.

### Fixed
- **Official MCP Registry Manifest (`server.json`):** Shortened `description` to `<= 100` characters to satisfy Official MCP Registry schema validation (`mcp-publisher validate server.json`).
- **Release Workflow (`PR #8`):** Passed explicit `--repo "${{ github.repository }}"` to `gh release view/upload/create` in `.github/workflows/release.yml` so future tag releases attach wheel, sdist, and `SHA256SUMS.txt` cleanly without requiring a checkout step.

### Changed
- **Hero Header (`PR #11`):** Replaced README header (`docs/assets/header.png`) with the 2027 Swiss Solarpunk AI/MCP schematic matching the `thoughtpunch` MCP family.
- **CI Dependencies (`PR #1`, `PR #2`):** Bumped `actions/checkout` to `v7` and `actions/setup-python` to `v7` across `.github/workflows/ci.yml`.
- **README Badges:** Added live PyPI version badge linking to [pypi.org/project/solar-monitor](https://pypi.org/project/solar-monitor/).

## [0.4.0] - 2026-12-09

### Added
- **Live PyPI Publication (`pip install solar-monitor` / `uvx solar-monitor mcp`):**
  - Published [solar-monitor 0.4.0 on PyPI](https://pypi.org/project/solar-monitor/0.4.0/) via GitHub Actions OIDC Trusted Publishing with SLSA Build Provenance Attestations, and bumped [thoughtpunch/homebrew-tap](https://github.com/thoughtpunch/homebrew-tap) to `v0.4.0`.
- **Multi-Arch Docker & Compose (`Dockerfile`, `.dockerignore`, `docker-compose.yml`):**
  - Lean multi-stage `python:3.12-slim` non-root container (`linux/amd64` + `linux/arm64` for Raspberry Pi, Synology/Unraid NAS, and home servers) with persistent `/data` volume and `HEALTHCHECK`.
  - 3-service `docker-compose.yml` running `poller` (`solar-monitor run`), `web` dashboard (`127.0.0.1:8077`), and `mcp` Streamable HTTP (`127.0.0.1:8078/mcp`, ready for Home Assistant's native MCP Client).
- **Automated Official Release Pipeline (`.github/workflows/release.yml`):**
  - Builds wheel & sdist, validates with `twine check`, generates **SLSA Build Provenance Attestations** (`actions/attest-build-provenance`), publishes to **PyPI via OIDC Trusted Publishing**, pushes multi-arch signed/SBOM images to **GHCR (`ghcr.io/thoughtpunch/solar-monitor`)**, and attaches release artifacts + `SHA256SUMS.txt` to GitHub Releases.
- **Official MCP Registry Manifest (`server.json`):**
  - Conforms to `https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json` for `io.github.thoughtpunch/solar-monitor` (PyPI `uvx` + GHCR OCI packages).
- **CI Security Audit, Docker Smoke Tests & GitHub Templates:**
  - Added `security-and-docker` CI job running `pip-audit`, `twine check`, `server.json` validation, and live Docker container smoke tests.
  - Added structured GitHub Issue Forms (`hardware-fixture.yml`, `bug_report.yml`, `adapter_request.yml`, `config.yml`) and `PULL_REQUEST_TEMPLATE.md`.

## [0.3.1] - 2026-12-09

### Added
- **Homebrew Distribution (`brew install thoughtpunch/tap/solar-monitor`):**
  - Published official formula in [thoughtpunch/homebrew-tap](https://github.com/thoughtpunch/homebrew-tap) installing both `solar-monitor` and `solar-monitor-mcp`.
  - Added XDG config fallback (`~/.config/solar-monitor/.env`) in `load_env()` so Homebrew and globally installed binaries load adapter credentials from any working directory.
  - Bundled `SKILL.md` in package data (`solar_monitor/static/skills/solar-monitor/SKILL.md`) so `solar-monitor mcp-config --client hermes` resolves to an existing skills directory under Homebrew installs.

## [0.3.0] - 2026-12-09

### Added
- **Sanitized Hardware Fixture Capture (`src/solar_monitor/fixtures.py`, `solar-monitor capture-fixture`):**
  - Captures a compact live hardware snapshot (`health`, `system_info`, `power_flow` + `raw`, `energy_stats`, and optional `--include-history` 12-point sample) with automatic recursive scrubbing of emails, phones, addresses, GPS coordinates, IP addresses, bearer/JWT tokens, secrets, and inverter/plant serial numbers so beta testers can safely share real inverter payloads on GitHub Issues.
- **First-Class Hermes Agent Support:**
  - Added `--client hermes` to `solar-monitor mcp-config` (and included `hermes` in `--client all`), generating ready-to-paste `~/.hermes/config.yaml` blocks wiring both `mcp_servers.solar-monitor` and `skills.external_dirs`.
  - Documented Hermes Agent integration in `README.md` and `docs/mcp.md`.
- **Transparent Hardware Verification Matrix & Real Mosquitto CI Integration:**
  - Added explicit `✅ Live Hardware Verified` vs `🧪 Protocol Verified` vs `⏳ Spec / Mock Verified (Beta Testers Wanted)` status badges in `README.md` and `docs/adapters.md`.
  - Added a live `eclipse-mosquitto:2` service-container integration test job in `.github/workflows/ci.yml` (`tests/test_mosquitto_integration.py`) verifying real MQTT v3.1.1 publish/subscribe round-trips on every push and PR.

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

[Unreleased]: https://github.com/thoughtpunch/solar-monitor/compare/v0.4.1...HEAD
[0.4.1]: https://github.com/thoughtpunch/solar-monitor/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/thoughtpunch/solar-monitor/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/thoughtpunch/solar-monitor/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/thoughtpunch/solar-monitor/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/thoughtpunch/solar-monitor/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/thoughtpunch/solar-monitor/releases/tag/v0.1.0
