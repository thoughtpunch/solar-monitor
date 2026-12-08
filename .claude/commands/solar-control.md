---
description: Safely preview or apply inverter backup reserve and operating mode changes (dry-run by default).
argument-hint: "<reserve=30 | mode=backup_only> [--apply]"
---

Safely manage inverter battery reserve and operating mode using the `solar-monitor` MCP server:

1. First call `solar_get_system_info` to check current reserve %, operating mode, and whether the active adapter supports write control (`set_backup_reserve`, `set_operation_mode`).
2. Parse the requested reserve % or mode (`self_consumption`, `backup_only`, `time_of_use`, `grid_charge`, `off_grid`) from `$ARGUMENTS`.
3. **Safety first**: ALWAYS run with `dry_run=true` first and show the preview result (`previous_value` -> `new_value`).
4. Only call with `dry_run=false` if the user explicitly passed `--apply` or explicitly confirmed the exact hardware change.
