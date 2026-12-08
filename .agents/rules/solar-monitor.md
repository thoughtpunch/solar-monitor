---
trigger: model_decision
description: Guidelines for developing, testing, and operating Solar Monitor adapters and MCP tools.
---

# Solar Monitor Engineering Rules

- All solar system providers MUST subclass `BaseSolarAdapter` in `src/solar_monitor/adapters/base.py` and normalize telemetry into `PowerFlow`, `EnergyStats`, `SystemInfo`, and `HistoricalPoint`.
- Sign conventions across all adapters:
  - `pv_power >= 0` (Watts)
  - `load_power >= 0` (Watts)
  - `battery_power >= 0` (Watts magnitude) with `is_charging: bool` indicating direction
  - `grid_power`: positive = importing from grid, negative = exporting to grid
- Hardware control methods (`set_backup_reserve`, `set_operation_mode`) MUST default to `dry_run=True` and validate bounds (`0 <= reserve_pct <= 100`).
- Never commit `.env`, API tokens, or `solar_monitor.db`. Use `SOLAR_ADAPTER=demo` or mocked HTTP responses in all automated tests.
- Run `venv/bin/pytest --cov=solar_monitor` and `venv/bin/ruff check src tests` before completing changes.
