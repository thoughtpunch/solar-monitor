# Solar Monitor Roadmap

**Solar Monitor** aims to be the open-source standard connecting every home solar & battery ecosystem to AI agents, MCP clients, and local-first energy intelligence.

---

## v0.1.0 — Universal Adapter & MCP Foundation (Current Release)
- [x] Normalized telemetry, energy, system, control, and health models (`models.py`)
- [x] Pluggable `BaseSolarAdapter` interface + Python entry-point plugin discovery
- [x] Top 5 home solar adapters: **Sol-Ark**, **Enphase**, **SolarEdge**, **Tesla Powerwall**, **Fronius**
- [x] Built-in physics-based **Demo Simulator** adapter (zero credentials required)
- [x] Full **MCP Server** (`solar-monitor-mcp`) with 16 tools, 5 resources, 4 prompts, stdio + Streamable HTTP transports, and `ToolAnnotations`
- [x] First-class slash commands & agent integrations for **Claude Code**, **OpenAI Codex**, and **Antigravity (AGY)**
- [x] Hourly-profile overnight battery depletion forecasting & what-if scenario simulator
- [x] Multi-channel alerts (macOS, ntfy.sh, iMessage, WhatsApp), SQLite WAL storage, outage postmortem analyzer, Vue 3 dashboard, and `/robots.txt`

---

## v0.2.0 — Direct Local Protocols & Intelligent Optimization (Current Release)
- [x] **SunSpec / Modbus TCP Adapter** — Pure-Python direct local LAN polling (`solark_deye`, `sunspec`, `victron`, `solaredge` register profiles)
- [x] **Home Assistant Bridge Adapter** — Pull live solar/battery entities & history via Home Assistant local REST API (50+ inverter brands)
- [x] **MQTT / SolarAssistant Bridge Adapter** — Pure-Python local MQTT v3.1.1 broker reader for SolarAssistant, Monitor-My-Solar, and Venus OS
- [x] **Zero-Key Solar Irradiance Forecasting** — Open-Meteo hourly GHI + thermal derating PV yield forecasts
- [x] **Solar Surplus & EV / Appliance Advisor** — `evcc`-inspired EV 240V Amp & appliance run-now advisor
- [x] **Time-of-Use (TOU) Tariff & Battery Planner** — 24-hour off-peak charging & peak-shaving schedule optimizer
- [x] **Automated Fault Diagnostics & Animated SVG Power-Flow Dashboard**

---

## v0.3.0 — Multi-Site Fleet, Solcast & Extended Alerting
- [ ] **Multi-site & Fleet Mode** — Monitor multiple inverters/properties in a single daemon, dashboard, and MCP session
- [ ] **Solcast Rooftop PV API** optional provider alongside Open-Meteo & OpenWeatherMap
- [ ] **Forecast Backtesting & Accuracy Metrics** — Track predicted vs actual morning SOC error (MAE / RMSE) in SQLite and auto-tune usable solar hours per season
- [ ] **Webhook, Discord, Slack & Telegram** alert channels alongside ntfy / iMessage / WhatsApp

---

## v0.4.0 — Autonomous Home Energy Agents
- [ ] **Smart Load Shedding Hooks** — Optional integrations with Home Assistant, Shelly, Kasa/Tapo, and EV chargers (OCPP / Tesla Wall Connector) to shift or shed loads automatically on critical forecasts
- [ ] **MCP Subscriptions & Live Push Alerts** — Stream real-time SOC threshold crossings and outage warnings directly to connected AI agents
- [ ] **Dashboard v2** — Adapter switcher UI, live what-if scenario slider, and outage timeline explorer
- [ ] **Docker / Compose & Systemd** official deployment bundles for Raspberry Pi and home servers

---

## Want to Shape the Roadmap?

- Request a new inverter/battery adapter via our [New Adapter Issue Template](.github/ISSUE_TEMPLATE/new-adapter.md)
- Read [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/adapters.md](docs/adapters.md) to build and submit an adapter plugin
