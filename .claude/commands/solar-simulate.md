---
description: Run a what-if solar/battery simulation (add battery kWh, shed watts, or test stormy weather).
argument-hint: "<e.g. +5kWh battery, -200W load, 90% clouds>"
---

Run a what-if solar & battery simulation based on `$ARGUMENTS` using the `solar-monitor` MCP server:

1. Parse the user's requested changes from `$ARGUMENTS` (extra battery capacity in Wh, load delta in W, tomorrow cloud cover %, or starting SOC %).
2. Call `solar_simulate_scenario` with the parsed parameters.
3. Show a crisp side-by-side comparison table of **Baseline** vs **Simulated** outcomes:
   - Usable energy available (Wh)
   - Energy needed overnight (Wh)
   - Surplus/deficit (Wh)
   - Projected morning SOC (%)
   - Estimated empty time & Risk level
   - Whether an outage was prevented
