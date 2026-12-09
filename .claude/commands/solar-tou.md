---
description: Generate a 24-hour Time-of-Use (TOU) battery charging, peak-shaving, and arbitrage schedule.
argument-hint: "[off_peak_rate=0.12 peak_rate=0.45 export_rate=0.08]"
---

Build a 24-hour Time-of-Use (TOU) tariff & battery optimization plan using the `solar-monitor` MCP server:

1. Parse any custom tariff rates or peak hours from `$ARGUMENTS` and call `solar_plan_tou` plus `solar_get_system_info`.
2. Present:
   - Whether off-peak arbitrage is profitable (accounting for battery round-trip losses)
   - Baseline vs optimized 24h cost and estimated annual savings
   - Recommended off-peak grid-charge hours and backup reserve %
   - Concise hour-by-hour action timeline (`grid_charge`, `self_consume`, `discharge_peak`, `export_surplus`).
3. If the active adapter supports remote reserve/mode control, offer to preview the adjustment in dry-run mode.
