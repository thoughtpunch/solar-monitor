# Contributing to Solar Monitor

Thank you for helping make **Solar Monitor** a leading open-source, AI-native home solar monitoring platform! We welcome bug reports, new solar system adapters, MCP tool improvements, documentation, and tests.

## Quick Development Setup

```bash
git clone https://github.com/thoughtpunch/solar-monitor.git
cd solar-monitor

python3 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"

# Verify tests & linting pass
pytest --cov=solar_monitor --cov-report=term-missing
ruff check src tests
```

## Adding a New Home Solar Adapter

We especially welcome adapters for additional inverter/battery ecosystems (e.g., **SMA**, **Growatt**, **Victron VRM**, **EG4**, **Huawei FusionSolar**, **GoodWe**, **Generac PWRcell**, **Home Assistant**, **SunSpec / Modbus TCP**).

### Adapter Checklist

1. Create `src/solar_monitor/adapters/<provider>.py` subclassing `BaseSolarAdapter`.
2. Define class metadata: `name`, `display_name`, `manufacturer`, `description`, `docs_url`, `capabilities`, and `config_fields`.
3. Follow universal sign conventions:
   - `pv_power >= 0` (W)
   - `load_power >= 0` (W)
   - `battery_power >= 0` (W magnitude) with `is_charging: bool`
   - `grid_power > 0` for grid import, `< 0` for grid export
4. Implement `authenticate()`, `get_power_flow()`, `get_energy_stats()`, and `get_system_info()`.
5. Optionally implement `get_historical_day(date_str)` and dry-run-first `set_backup_reserve()` / `set_operation_mode()` honoring `self.is_live_control_allowed()`.
6. Register the adapter and aliases in `src/solar_monitor/adapters/registry.py`.
7. Add comprehensive unit tests with mocked HTTP responses (never require live credentials in tests).
8. Document configuration variables in `docs/adapters.md` and `.env.example`.

## Pull Request Standards

- Keep PRs focused and well-tested (aim for >90% coverage on new code).
- Pass `ruff check src tests` with zero warnings.
- Never commit `.env`, API tokens, or personal `solar_monitor.db` files.
- Update `CHANGELOG.md` under `[Unreleased]` for user-visible changes.
