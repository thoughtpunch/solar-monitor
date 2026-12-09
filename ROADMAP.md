# Solar Monitor Roadmap

**Solar Monitor** aims to be the open-source standard connecting every home solar & battery ecosystem to AI agents, MCP clients, and local-first energy intelligence.

---

## v0.1.0 — Universal Adapter & MCP Foundation (Shipped)
- [x] Normalized telemetry, energy, system, control, and health models (`models.py`)
- [x] Pluggable `BaseSolarAdapter` interface + Python entry-point plugin discovery
- [x] Top 5 home solar adapters: **Sol-Ark**, **Enphase**, **SolarEdge**, **Tesla Powerwall**, **Fronius**
- [x] Built-in physics-based **Demo Simulator** adapter (zero credentials required)
- [x] Full **MCP Server** (`solar-monitor-mcp`) with 16 tools, 5 resources, 4 prompts, stdio + Streamable HTTP transports, and `ToolAnnotations`
- [x] First-class slash commands & agent integrations for **Claude Code**, **OpenAI Codex**, and **Antigravity (AGY)**
- [x] Hourly-profile overnight battery depletion forecasting & what-if scenario simulator
- [x] Multi-channel alerts (macOS, ntfy.sh, iMessage, WhatsApp), SQLite WAL storage, outage postmortem analyzer, Vue 3 dashboard, and `/robots.txt`

---

## v0.2.0 — Direct Local Protocols & Intelligent Optimization (Shipped)
- [x] **SunSpec / Modbus TCP Adapter** — Pure-Python direct local LAN polling (`solark_deye` with F1-F64 fault decoding & temps, `sunspec`, `victron`, `solaredge`)
- [x] **Home Assistant Bridge Adapter** — Pull live solar/battery entities & history via Home Assistant local REST API
- [x] **MQTT / SolarAssistant Bridge Adapter** — Pure-Python local MQTT v3.1.1 broker reader for SolarAssistant, Monitor-My-Solar, and Venus OS
- [x] **Deep Sol-Ark Cloud Enrichment** — Inverter SN auto-discovery, BMS battery temp/voltage, off-grid status, per-MPPT strings, split-phase L1/L2 AC, daily energy breakdown
- [x] **Zero-Key Solar Irradiance Forecasting** — Open-Meteo hourly GHI + thermal derating PV yield forecasts
- [x] **Solar Surplus & EV / Appliance Advisor** (`evcc`-inspired) & **24-Hour TOU Tariff Planner** (`EMHASS`/`Predbat`-inspired)
- [x] **Automated Fault Diagnostics & Animated SVG Power-Flow Dashboard**

---

## v0.3.x — Community Verification, Hermes Agent & Homebrew (Shipped)
- [x] **One-Command Sanitized Fixture Capture** (`solar-monitor capture-fixture`) scrubbing all PII, tokens, IPs, GPS coords, and IDs
- [x] **Transparent Hardware Verification Matrix** & pinned [Beta Testers Issue #5](https://github.com/thoughtpunch/solar-monitor/issues/5)
- [x] **First-Class Hermes Agent Support** (`solar-monitor mcp-config --client hermes` + bundled `SKILL.md`)
- [x] **Live Eclipse Mosquitto 2 CI Integration** & **Official Homebrew Formula** (`brew install thoughtpunch/tap/solar-monitor`) + `~/.config/solar-monitor/.env`

---

## v0.4.0 — Official Packaging, Multi-Arch Docker & Supply-Chain Security (Current)
- [x] **Multi-Arch Docker (`linux/amd64` + `linux/arm64`)** on GHCR (`ghcr.io/thoughtpunch/solar-monitor`) + `docker-compose.yml` (Poller + Dashboard + Streamable HTTP MCP)
- [x] **PyPI Trusted Publishing (OIDC)** & **SLSA Build Provenance Attestations** in `.github/workflows/release.yml`
- [x] **Official MCP Registry Manifest** (`server.json` for PyPI/`uvx` + OCI)
- [x] **CI Dependency Security Audit (`pip-audit`)**, wheel metadata check (`twine check`), Docker smoke test, and structured GitHub Issue & PR templates

---

## v0.5.0 — Smart-Home Backplanes & Deep Local Interoperability (Next)
- [ ] **Home Assistant MQTT Auto-Discovery Publisher** — Publish overnight risk, sunrise SOC, usable surplus W, EV amps, and diagnostics score to MQTT so HA, Node-RED, openHAB, and evcc automate natively
- [ ] **Home Assistant Native MCP Client Hardening** — Optional LAN Bearer Token auth (`SOLAR_MCP_TOKEN`) + official Home Assistant Add-on repository manifest
- [ ] **Dynamic SunSpec Modbus Model Walker** — Auto-discover SunSpec Models 101/103/124/160 from base `40000` without static register offsets
- [ ] **Multi-site & Fleet Mode** + **Solcast Rooftop PV** + **Forecast Backtesting (MAE/RMSE)** + **Discord/Slack/Telegram alerts**
- [ ] **Matter 1.4 / 1.5 HEMS** evaluation once residential Matter solar inverters ship broadly

---

## Want to Shape the Roadmap?

- Submit a real inverter fixture via our [Hardware Fixture Form](.github/ISSUE_TEMPLATE/hardware-fixture.yml) or [Issue #5](https://github.com/thoughtpunch/solar-monitor/issues/5)
- Request a new inverter/battery adapter via our [New Adapter Issue Form](.github/ISSUE_TEMPLATE/adapter_request.yml)
- Read [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/adapters.md](docs/adapters.md) to build and submit an adapter plugin
