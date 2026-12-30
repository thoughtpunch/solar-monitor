---
name: solar-optimize
description: "Analyze 30-day hourly home consumption patterns and recommend load shifting to maximize solar self-consumption."
---

Optimize home solar self-consumption and overnight battery margin using the `solar-monitor` MCP server:

1. Call `solar_get_hourly_profile` (default 30 days, or `<user-provided arguments>`), `solar_get_daily_summary`, and `solar_get_status`.
2. Identify the highest-consumption hours occurring outside peak solar generation (before 9am or after 5pm).
3. Recommend specific load shifts (EV charging, laundry, dishwasher, water heater, pool pump, HVAC pre-cooling) into peak PV hours (10am–3pm).
4. Estimate overnight Wh savings and morning SOC improvement using `solar_simulate_scenario`.
