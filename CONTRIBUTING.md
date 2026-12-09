# Contributing to Solar Monitor

Thank you for helping make **Solar Monitor** the leading open-source, AI-native home solar & battery monitoring platform! We welcome bug reports, new inverter/BMS adapters, Modbus register profiles, MCP tool improvements, analytics enhancements, documentation, and tests.

---

## Quick Development Setup

```bash
git clone https://github.com/thoughtpunch/solar-monitor.git
cd solar-monitor

python3 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"

# Run the full test suite with coverage (CI enforces >= 85%)
pytest --cov=solar_monitor --cov-report=term-missing --cov-fail-under=85

# Run linter (zero errors required)
ruff check src tests

# Smoke-test CLI and MCP with zero hardware credentials
solar-monitor adapters
solar-monitor status --adapter demo
solar-monitor surplus --adapter demo
solar-monitor tou --adapter demo
solar-monitor diagnose --adapter demo
```

---

## Project Architecture

| Path | Responsibility |
|------|---------------|
| `src/solar_monitor/models.py` | Normalized `PowerFlow`, `EnergyStats`, `SystemInfo`, `ControlActionResult`, and `AdapterHealth` models |
| `src/solar_monitor/adapters/` | Pluggable adapters (`solark`, `enphase`, `solaredge`, `tesla`, `fronius`, `modbus`, `homeassistant`, `mqtt`, `demo`) + `registry.py` |
| `src/solar_monitor/mcp_server.py` | FastMCP/MCPServer exposing 20 tools, 6 resources, and 6 prompts over stdio & Streamable HTTP |
| `src/solar_monitor/irradiance.py` | Zero-API-key Open-Meteo hourly GHI irradiance & PV yield forecasting |
| `src/solar_monitor/advisor.py` | Real-time solar surplus, EV charging amps, and appliance scheduling advisor |
| `src/solar_monitor/tou.py` | 24-hour Time-of-Use tariff & battery arbitrage schedule planner |
| `src/solar_monitor/diagnostics.py` | Automated 0–100 system health score and anomaly detection |
| `src/solar_monitor/forecast.py` | Overnight battery depletion forecasting & what-if scenario simulator |
| `src/solar_monitor/database.py` | SQLite WAL storage and hourly/daily analytics queries |
| `src/solar_monitor/web.py` & `web/index.html` | Local REST API, animated SVG energy-flow dashboard, and `/robots.txt` |
| `src/solar_monitor/cli.py` | Unified `solar-monitor` CLI |

---

## Adding a New Home Solar Adapter or Modbus Profile

We welcome adapters for additional ecosystems (e.g., **SMA**, **Growatt**, **EG4**, **Huawei FusionSolar**, **GoodWe**, **Generac PWRcell**, **Victron VRM Cloud**) as well as new register profiles in `src/solar_monitor/adapters/modbus.py`.

### Adapter Checklist

1. Create `src/solar_monitor/adapters/<provider>.py` subclassing `BaseSolarAdapter`.
2. Define class metadata: `name`, `display_name`, `manufacturer`, `description`, `docs_url`, `capabilities`, and `config_fields`.
3. Follow **universal sign conventions** strictly:
   - `pv_power >= 0` (Watts)
   - `load_power >= 0` (Watts)
   - `battery_power >= 0` (Watts magnitude) paired with `is_charging: bool`
   - `grid_power > 0` for grid import, `< 0` for grid export
4. Implement `authenticate()`, `get_power_flow()`, `get_energy_stats()`, and `get_system_info()`.
5. Optionally implement:
   - `get_historical_day(date_str)` for historical SQLite backfill.
   - `set_backup_reserve()` and/or `set_operation_mode()` — **MUST default to `dry_run=True` and enforce `self.is_live_control_allowed()` (`SOLAR_ALLOW_CONTROL=1`)** before writing to live hardware.
6. Register the adapter and aliases in `src/solar_monitor/adapters/registry.py` and export it in `src/solar_monitor/adapters/__init__.py`.
7. Add mocked unit/loopback tests under `tests/` (CI runs offline with zero live credentials).
8. Document env vars in `.env.example` and `docs/adapters.md`.

### Adding an MCP Tool

- Every read-only tool MUST declare `ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, ...)` so AI clients like OpenAI Codex, Claude Code, and Antigravity can safely auto-execute read queries in sandboxed modes.
- Every hardware-mutating tool MUST default to `dry_run=True`, require `SOLAR_ALLOW_CONTROL=1` for live execution, and never silently swallow safety errors.
- Keep `tests/test_mcp_server.py`, `docs/mcp.md`, and `.agents/skills/solar-monitor/SKILL.md` in sync.

---

## Pull Request & Code Quality Standards

- Branch from `main` using descriptive branch names (`feat/...`, `fix/...`, `docs/...`).
- Keep PRs focused, well-tested, and passing on **Python 3.11, 3.12, and 3.13** (`CI` matrix).
- Maintain `>= 85%` total coverage (aim for `>= 90%` on new modules) and **0** `ruff check` warnings.
- **Never commit secrets**: `.env`, API tokens, OAuth caches, and `solar_monitor.db` are gitignored — double-check `git diff --cached` before pushing.
- Redact tokens/API keys from error messages and logs using `redact_secrets()`.
- Update `CHANGELOG.md` under `[Unreleased]` for user-visible changes.

---

## Reporting Bugs & Security Vulnerabilities

- **Bugs & feature requests:** Open an issue on [GitHub Issues](https://github.com/thoughtpunch/solar-monitor/issues) with your Python version, adapter name, and sanitized logs.
- **Security vulnerabilities:** Please follow [SECURITY.md](./SECURITY.md) and report privately via GitHub Private Vulnerability Reporting rather than opening a public issue.
