---
description: Check live solar surplus for EV charging (240V amps) and high-draw appliances (dryer, dishwasher, water heater).
argument-hint: "[watts] [duration_h] [adapter]"
---

Check whether high-draw appliances or EV charging can safely run on solar surplus using the `solar-monitor` MCP server:

1. Call `solar_surplus_advisor` (passing `requested_load_w` and `requested_duration_h` if specified in `$ARGUMENTS`) and `solar_get_irradiance_forecast`.
2. Report:
   - Instant surplus (W) and battery-protected usable surplus (W)
   - Recommended 240V EV charging current (Amps)
   - Remaining solar production expected today (kWh) and peak solar hour
   - Clear RUN NOW vs DEFER verdict for the requested load and common household appliances.
