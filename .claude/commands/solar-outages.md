---
description: Analyze historical battery outages, back-predict evening causes, and recommend safe evening SOC thresholds.
argument-hint: "[safety_cutoff_pct]"
---

Perform a historical solar battery outage analysis using the `solar-monitor` MCP server:

1. Call `solar_analyze_outages` (use `safety_cutoff_pct` from `$ARGUMENTS` if provided, default 20) and `solar_get_system_info`.
2. Summarize:
   - Total outages found, dates, durations, and recovery times
   - Evening-before SOC (6pm and 10pm) and average/peak overnight loads
   - Comparison between safe nights and outage nights, including the calculated recommended 6pm alert threshold
3. Run `solar_simulate_scenario` with `extra_capacity_wh=5000` (one additional 5kWh battery module) under 80% cloud cover to show how much resilience an upgrade adds.
4. Provide actionable recommendations prioritized by ROI (load shifting vs battery expansion).
