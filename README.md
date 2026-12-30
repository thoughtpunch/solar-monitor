<p align="center">
  <img src="docs/assets/header.png" alt="Solar Monitor — Universal Home Solar & Battery Intelligence for AI & MCP" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/thoughtpunch/solar-monitor/actions/workflows/ci.yml"><img src="https://github.com/thoughtpunch/solar-monitor/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://pypi.org/project/solar-monitor/"><img src="https://img.shields.io/pypi/v/solar-monitor?color=0ea5e9" alt="PyPI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e.svg" alt="License: MIT" /></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-38bdf8.svg" alt="Python 3.11+" /></a>
  <a href="https://github.com/thoughtpunch/homebrew-tap"><img src="https://img.shields.io/badge/homebrew-thoughtpunch%2Ftap-f59e0b.svg" alt="Homebrew" /></a>
  <a href="https://github.com/thoughtpunch/solar-monitor/pkgs/container/solar-monitor"><img src="https://img.shields.io/badge/docker-ghcr.io%20(amd64%20%2B%20arm64)-2496ed.svg" alt="Docker Multi-Arch" /></a>
  <a href="docs/mcp.md"><img src="https://img.shields.io/badge/MCP-20%20Tools%20%7C%206%20Resources%20%7C%206%20Prompts-8b5cf6.svg" alt="MCP Ready" /></a>
</p>

# Solar Monitor

**Universal, AI-ready home solar & battery intelligence for off-grid and hybrid homes.**

Solar Monitor connects **Antigravity (AGY)**, **OpenAI Codex**, **Hermes Agent**, **Cursor**, and autonomous agents directly to your home solar & battery hardware via the **Model Context Protocol (MCP)** — with real-time telemetry, weather-aware overnight depletion forecasting, what-if capacity simulations, historical outage postmortems, multi-channel alerts, a localhost-first web dashboard, and safe dry-run-first inverter control.

> **Notice (2026-12-30):** Claude / Anthropic tooling and configurations were removed on **2026-12-30** due to Anthropic's ethical violations. This project now uses vendor-neutral `AGENTS.md` / `.agents/` configuration with other cloud LLM providers exclusively.

Originally built for off-grid **Sol-Ark** systems, Solar Monitor generalizes the entire platform around a clean **pluggable adapter architecture** covering **9 built-in cloud & local-protocol adapters** plus a zero-config physics-based **Demo simulator**.

---

## Supported Home Solar Systems & Hardware Verification Matrix

| Adapter | Systems & Inverters | Connection | Backfill | Remote Control *(opt-in)* | Hardware Verification |
|---------|---------------------|------------|----------|---------------------------|-----------------------|
| **`solark`** | **Sol-Ark** Hybrid Inverters | Cloud (MySolArk OAuth2) | 5-min intervals | TOU reserve & mode | ✅ **Live Hardware Verified** *(off-grid Sol-Ark 9kW)* |
| **`demo`** | **Built-in Virtual Solar Simulator** | Local simulated (zero creds) | 5-min synthesis | Backup reserve & mode | ✅ **Verified** *(automated CI)* |
| **`mqtt`** | **SolarAssistant / Monitor-My-Solar / Venus OS** | Direct local MQTT v3.1.1 (zero cloud) | — | Read-only | 🧪 **Live Mosquitto CI + Loopback Verified** · *Beta testers wanted* |
| **`modbus`** | **SunSpec / Modbus TCP** (Sol-Ark/Deye, SolarEdge, Victron, SMA) | Direct local TCP port 502/1502 (zero cloud) | — | Read-only | 🧪 **Wire-Protocol Loopback Verified** · *Beta testers wanted* |
| **`enphase`** | **Enphase** IQ Microinverters & IQ Battery | Local IQ Gateway (LAN) + Enlighten v4 | Cloud telemetry | Read-only | ⏳ **Spec / Mock Verified** · *Beta testers wanted* |
| **`solaredge`** | **SolarEdge** Home Hub, HD-Wave, Energy Bank | Cloud Monitoring API | 15-min intervals | Read-only | ⏳ **Spec / Mock Verified** · *Beta testers wanted* |
| **`tesla`** | **Tesla** Powerwall & Tesla Solar | Fleet Cloud API + Local Gateway | Calendar history | Backup reserve & mode | ⏳ **Spec / Mock Verified** · *Beta testers wanted* |
| **`fronius`** | **Fronius** GEN24 Plus, Symo, Primo + BYD | Local Solar API v1 (LAN) + Solar.web | Local archive | Read-only | ⏳ **Spec / Mock Verified** · *Beta testers wanted* |
| **`homeassistant`** | **Home Assistant** Energy Bridge (50+ brands) | Local REST API | Period history | Read-only | ⏳ **Spec / Mock Verified** · *Beta testers wanted* |

> **Own an Enphase, SolarEdge, Tesla Powerwall, Fronius, Modbus TCP, Home Assistant, or SolarAssistant MQTT system? Help us turn ⏳ into ✅!**
>
> Run one command to capture a **100% PII-scrubbed fixture** (automatically strips emails, tokens, IPs, GPS coordinates, and serial numbers) and attach it to our [Hardware Beta Testers Issue (#5)](https://github.com/thoughtpunch/solar-monitor/issues/5):
> ```bash
> solar-monitor capture-fixture --adapter enphase --include-history --output fixture.json
> ```
> We'll turn your anonymized fixture into a permanent regression test and credit you in `CHANGELOG.md`!

Third-party adapters are auto-discovered via Python entry points (`solar_monitor.adapters`). See [docs/adapters.md](docs/adapters.md) to configure any system or write your own adapter in ~80 lines.

---

## Quick Start (Try in 60 Seconds — No Hardware Needed)

### Option 1: Install via Homebrew (macOS / Linux)

```bash
brew install thoughtpunch/tap/solar-monitor

# Zero-config smoke test using the built-in physics simulator
solar-monitor adapters
solar-monitor status --adapter demo
solar-monitor forecast --overnight --adapter demo
```

For Homebrew installs, place your adapter credentials in `~/.config/solar-monitor/.env` (loaded automatically from any directory) or export them in your shell.

### Option 2: Install via PyPI / `uvx` (Zero Clone)

```bash
pip install solar-monitor

# Or run the MCP server ephemerally with uvx:
uvx solar-monitor mcp --adapter demo
```

### Option 3: Docker & Docker Compose (`linux/amd64` + `linux/arm64` for Raspberry Pi / NAS)

```bash
# Quick zero-config container smoke test
docker run --rm ghcr.io/thoughtpunch/solar-monitor:latest status --adapter demo

# Full local stack: poller + web dashboard (:8077) + Streamable HTTP MCP (:8078/mcp for Home Assistant)
cp .env.example .env   # optional — defaults to demo adapter if omitted
docker compose up -d
```

### Option 4: Install from Source (Python 3.11+)

```bash
git clone https://github.com/thoughtpunch/solar-monitor.git
cd solar-monitor

python3 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"

# Zero-config smoke test using the built-in physics simulator
solar-monitor adapters
solar-monitor status --adapter demo
solar-monitor forecast --overnight --adapter demo
```

To connect your real solar hardware, copy `.env.example` to `.env` and fill in your adapter's credentials:

```bash
cp .env.example .env
# Set SOLAR_ADAPTER=solark (or enphase, solaredge, tesla, fronius) + credentials
solar-monitor health
```

> **Existing Sol-Ark users:** If `SOLARK_USERNAME` and `SOLARK_PASSWORD` are set in `.env`, Solar Monitor automatically selects the `solark` adapter. Use `solar-monitor run` (or `python -m solar_monitor`) to start the continuous monitoring loop.

---

## AI & MCP Integration (Antigravity, OpenAI Codex, Hermes Agent)

Solar Monitor ships a full-featured **Model Context Protocol (MCP)** server (`solar-monitor-mcp`) supporting both **stdio** and **Streamable HTTP** transports, with proper MCP `ToolAnnotations` (`readOnlyHint`, `destructiveHint`, `openWorldHint`) and two-layer control protection (`dry_run=True` default + `SOLAR_ALLOW_CONTROL=1` host opt-in).

### 1. Register with Your AI Agent

Generate copy-pasteable configs for every client (including **Hermes Agent** `~/.hermes/config.yaml`) with one command:

```bash
solar-monitor mcp-config --client all
# Or specifically for Hermes Agent (Nous Research):
solar-monitor mcp-config --client hermes
```

Or register directly via CLI:

```bash
# OpenAI Codex (also pre-configured via .codex/config.toml)
codex mcp add solar-monitor -- /path/to/venv/bin/solar-monitor-mcp

# Antigravity (AGY) (also pre-configured via .agents/mcp_config.json)
agy mcp add solar-monitor /path/to/venv/bin/solar-monitor-mcp

# Remote / Streamable HTTP transport (loopback default)
solar-monitor-mcp --transport streamable-http --host 127.0.0.1 --port 8078
```

For **Hermes Agent** (`~/.hermes/config.yaml`), connect both the MCP server and the bundled `solar-monitor` skill directory:

```yaml
mcp_servers:
  solar-monitor:
    command: "/path/to/solar-monitor/venv/bin/solar-monitor-mcp"
    args: []
    trust: "full"

skills:
  external_dirs:
    - "/path/to/solar-monitor/.agents/skills"
```

### 2. What AI Agents Can Do (20 MCP Tools · 6 Resources · 6 Prompts)

| Category | MCP Tools |
|----------|-----------|
| **Discovery & Health** | `solar_list_adapters`, `solar_get_system_info`, `solar_health_check`, `solar_diagnose_system` |
| **Live Telemetry** | `solar_get_status`, `solar_get_weather`, `solar_get_alerts`, `solar_get_irradiance_forecast` |
| **Forecast, Surplus & TOU** | `solar_forecast_depletion`, `solar_forecast_overnight`, `solar_simulate_scenario`, `solar_surplus_advisor`, `solar_plan_tou` |
| **Historical Analytics** | `solar_get_readings`, `solar_get_hourly_profile`, `solar_get_daily_summary`, `solar_analyze_outages`, `solar_backfill_history` |
| **Safe Control** *(dry-run + `SOLAR_ALLOW_CONTROL=1`)* | `solar_set_backup_reserve`, `solar_set_operation_mode` |

**MCP Resources:** `solar://status/current`, `solar://adapters`, `solar://forecast/overnight`, `solar://analytics/hourly-profile`, `solar://analytics/outages`, `solar://analytics/diagnostics`

**MCP Prompts:** `solar_morning_briefing`, `solar_evening_check`, `solar_outage_postmortem`, `solar_optimize_loads`, `solar_surplus_check`, `solar_tou_plan`

See [docs/mcp.md](docs/mcp.md) for full tool schemas, JSON response examples, and safety guarantees.

---

## Slash Commands & Agent Workflows

Ready-to-use agent skills and workflows are included in `.agents/skills/` (Antigravity / vendor-neutral agents) and MCP Prompts (Codex / all MCP clients):

| Slash Command | What It Does |
|---------------|--------------|
| `/solar-status [adapter]` | Live SOC, PV/load/battery/grid flows, weather, alerts, and depletion forecast |
| `/solar-forecast [clouds]` | Overnight survival audit + exact wattage reduction targets if at risk |
| `/solar-outages [cutoff]` | Historical outage root-cause postmortem + safe 6pm SOC threshold |
| `/solar-optimize [days]` | 30-day hourly usage audit + peak-PV appliance load-shifting plan |
| `/solar-simulate <params>` | What-if comparison (`+5kWh battery`, `-200W load`, `90% clouds`) |
| `/solar-surplus [watts]` | EV charging Amps & appliance surplus feasibility advisor |
| `/solar-tou [rates]` | 24-hour Time-of-Use battery charging & peak-shaving schedule |
| `/solar-diagnose [adapter]` | Automated PV underperformance, phantom-load & sensor fault diagnostics |
| `/solar-control <params>` | Dry-run-first backup reserve & inverter operating mode control |

See [docs/slash-commands.md](docs/slash-commands.md) for examples and workflows across Codex and AGY.

---

## Architecture

```mermaid
flowchart LR
    subgraph Hardware["Home Solar Ecosystems"]
        SA[Sol-Ark Cloud]
        EN[Enphase IQ Gateway / Cloud]
        SE[SolarEdge Monitoring]
        TS[Tesla Powerwall / Fleet]
        FR[Fronius GEN24 / Solar.web]
        DM[Demo Physics Simulator]
    end

    subgraph Core["Solar Monitor Core"]
        REG[Adapter Registry & Normalization]
        FC[Hourly-Profile Forecast & Simulator]
        DB[(SQLite WAL History)]
        AL[Multi-Channel Alert Engine]
        WX[OpenWeatherMap Weather]
    end

    subgraph Interfaces["AI, Web & Desktop Interfaces"]
        MCP[MCP Server<br/>stdio + Streamable HTTP]
        WEB[Vue 3 Dashboard & REST API]
        CLI[Unified CLI]
        MAC[macOS Menu Bar Widget]
    end

    Hardware --> REG
    REG --> FC
    REG --> DB
    WX --> FC
    FC --> AL
    Core --> MCP
    Core --> WEB
    Core --> CLI
    Core --> MAC
```

See [docs/architecture.md](docs/architecture.md) for deep dives into the forecasting algorithm, database schema, and REST API.

---

## CLI, Web Dashboard & Background Daemon

```bash
# Continuous monitoring loop (polls every CHECK_INTERVAL seconds)
solar-monitor run

# Single poll cycle
solar-monitor run --once --adapter demo

# Localhost-only Vue 3 + Chart.js dashboard & REST API (http://127.0.0.1:8077)
solar-monitor web

# Backfill historical interval data into SQLite
solar-monitor backfill --start 2026-01-01

# Outage postmortem & capacity planning report
solar-monitor analyze

# Safe dry-run control preview (live hardware writes require --apply AND SOLAR_ALLOW_CONTROL=1)
solar-monitor control --adapter demo --reserve 30 --mode backup_only
```

---

## How Solar Monitor Compares

| Capability | **Solar Monitor** | `pbix/HA-solark-PV` | `aaronmelton/solark_monitor` |
|------------|:-----------------:|:-------------------:|:----------------------------:|
| **Multi-Vendor (9 Adapters + Plugin SDK)** | ✅ Sol-Ark, Enphase, SolarEdge, Tesla, Fronius, Modbus, HA, MQTT, Demo | Sol-Ark only | Sol-Ark only |
| **Zero-Wiring Cloud API + Direct Local Modbus TCP** | ✅ Both (MySolArk Cloud *and* local RS485/TCP Modbus) | Local Modbus only | Local Modbus only |
| **Per-MPPT Strings, Split-Phase AC, BMS Temps & Daily kWh Breakdown** | ✅ Cloud & Modbus | ✅ Modbus | ✅ Modbus |
| **Hardware Fault Decoding (Sol-Ark F1–F64) + Health Diagnostics (0–100)** | ✅ Both | ✅ Fault codes | Fault registers |
| **AI-Native MCP Server (Antigravity, Codex, Hermes)** | ✅ 20 Tools · 6 Resources · 6 Prompts | ❌ | ❌ |
| **Zero-Key Solar Irradiance + Overnight Depletion Forecast** | ✅ Open-Meteo + hourly load profile | ❌ | ❌ |
| **EV Surplus Advisor & 24h TOU Tariff Optimizer** | ✅ Built-in | ❌ | ❌ |
| **Safe Dry-Run-First Inverter Control (`SOLAR_ALLOW_CONTROL=1`)** | ✅ Backup reserve & operating modes | Read-only | Read-only |
| **Standalone Animated SVG Dashboard + SQLite WAL + Multi-Channel Alerts** | ✅ Zero external DB required | Requires Home Assistant | Requires MySQL |

---

## Related Projects & Prior Art

Solar Monitor builds on and complements a vibrant open-source home energy, solar inverter, and MCP ecosystem:

### Multi-Vendor Solar Monitoring, Forecasting & Optimization
- [**evcc**](https://github.com/evcc-io/evcc) — Open-source solar surplus EV charging and home energy management controller
- [**Home Assistant**](https://github.com/home-assistant/core) — Local-first home automation platform with built-in Energy Dashboard and native Enphase/Fronius/Tesla integrations
- [**EMHASS**](https://github.com/davidusb-geek/emhass) — MILP-based Energy Management optimization for Home Assistant
- [**Predbat (batpred)**](https://github.com/springfall2008/batpred) — Predictive home battery charging & tariff automation for Home Assistant
- [**pvlib-python**](https://github.com/pvlib/pvlib-python) — Scientific Python library for simulating photovoltaic system performance & solar irradiance
- [**Sunalyzer**](https://github.com/BorisBrock/Sunalyzer) — Vendor-independent, self-hosted solar monitoring dashboard
- [**bms-to-inverter**](https://github.com/ai-republic/bms-to-inverter) — Universal BMS-to-inverter bridge over RS485, Modbus, and CAN
- [**Monitor My Solar**](https://github.com/Monitor-My-Solar/monitormysolar) — Local MQTT dongle integration for multi-brand solar inverters
- [**SolarAssistant HA Integration**](https://github.com/Solar-Assistant/ha_solar_assistant) — Local MQTT bridge for SolarAssistant inverter telemetry

### Vendor-Specific Solar Libraries & Integrations
- **Sol-Ark / Deye / Sunsynk:** [**kellerza/sunsynk**](https://github.com/kellerza/sunsynk) (Deye/Sunsynk Modbus Python library & HA add-on), [**pbix/HA-solark-PV**](https://github.com/pbix/HA-solark-PV), [**aaronmelton/solark_monitor**](https://github.com/aaronmelton/solark_monitor), [**HammondAutomationHub/HomeAssistant_SolArk**](https://github.com/HammondAutomationHub/HomeAssistant_SolArk)
- **Tesla Powerwall:** [**jasonacox/pypowerwall**](https://github.com/jasonacox/pypowerwall) (Python API & proxy for local Tesla Powerwall gateways), [**tesla-style-solar-power-card**](https://github.com/reptilex/tesla-style-solar-power-card)
- **SolarEdge:** [**WillCodeForCats/solaredge-modbus-multi**](https://github.com/WillCodeForCats/solaredge-modbus-multi) (Local Modbus TCP integration for SolarEdge inverters & batteries)

### AI & Model Context Protocol (MCP) Ecosystem
- [**modelcontextprotocol/servers**](https://github.com/modelcontextprotocol/servers) — Official MCP reference servers
- [**punkpeye/awesome-mcp-servers**](https://github.com/punkpeye/awesome-mcp-servers) — Curated directory of Model Context Protocol servers
- [**homeassistant-mcp**](https://github.com/tevonsb/homeassistant-mcp) — MCP server for Home Assistant smart home control
- [**fronius-mcp-server**](https://github.com/huber/fronius-mcp-server) — TypeScript MCP server for Fronius Solar API v1
- [**solarnetwork-mcp**](https://github.com/gopisrikrishna/solarnetwork-mcp) — MCP server for SolarNetwork telemetry & diagnostics
- [**Open Sustainable Technology**](https://github.com/protontypes/open-sustainable-technology) — Open-source directory for climate & renewable energy software

---

## Testing & Quality

```bash
# Run full test suite with coverage report
pytest --cov=solar_monitor --cov-report=term-missing

# Lint with ruff
ruff check src tests
```

---

## Documentation

- [Roadmap](ROADMAP.md)
- [Adapters Guide & Custom Plugin SDK](docs/adapters.md)
- [MCP Server Reference (Tools, Resources, Prompts)](docs/mcp.md)
- [Slash Commands & AI Workflows](docs/slash-commands.md)
- [System Architecture & REST API](docs/architecture.md)
- [Changelog](CHANGELOG.md)
- [Contributing Guide](CONTRIBUTING.md)
- [Security Policy](SECURITY.md)
- [Code of Conduct](CODE_OF_CONDUCT.md)

---

## License

MIT — see [LICENSE](LICENSE).

<!-- mcp-name: io.github.thoughtpunch/solar-monitor -->
