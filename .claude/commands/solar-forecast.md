---
description: Run an overnight battery survival forecast and calculate load reductions needed to last until morning solar.
argument-hint: "[adapter or cloud_cover_pct]"
---

Run an overnight battery survival assessment using the `solar-monitor` MCP server:

1. Call `solar_get_status` and `solar_forecast_overnight` (passing any adapter or cloud cover override from `$ARGUMENTS`).
2. Report:
   - Current SOC % and expected overnight average load (W)
   - Tomorrow's cloud forecast (%) and estimated usable solar arrival hour
   - Hours on battery, energy needed (Wh), usable energy available (Wh), and surplus/deficit (Wh)
   - Projected morning SOC %, estimated cutoff time (or "N/A"), and risk level
3. If `will_survive` is false or risk is `watch`/`warning`/`critical`, call `solar_simulate_scenario` with `load_delta_w=-150` and `load_delta_w=-300` to give concrete wattage targets and appliance suggestions.
