---
description: Check live home solar generation, battery SOC, power flows, active alerts, and real-time depletion forecast.
argument-hint: "[adapter: solark|enphase|solaredge|tesla|fronius|demo]"
---

Check the current status of the home solar and battery system using the `solar-monitor` MCP server:

1. Call `solar_get_status` (pass `adapter` if `$ARGUMENTS` specifies one, and `include_weather=true`).
2. Present a clean, scannable dashboard summary showing:
   - Active adapter, site ID, and connection mode
   - Battery SOC % and charge/discharge rate (W)
   - Solar PV output (W), Home Load (W), and Grid import/export (W)
   - Today's cumulative generation (kWh)
   - Real-time forecast: estimated SOC at usable morning solar, hours until empty (if draining), and risk level (`ok` / `watch` / `warning` / `critical`)
   - Current weather & any active situational alerts
3. If the risk level is `watch`, `warning`, or `critical`, recommend immediate load-reduction steps.
