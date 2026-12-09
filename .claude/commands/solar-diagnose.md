---
description: Run automated solar & battery fault diagnostics (PV underperformance, phantom night loads, sensor flatlines, thermals).
argument-hint: "[adapter]"
---

Run a comprehensive solar & battery health diagnostic using the `solar-monitor` MCP server:

1. Call `solar_diagnose_system` (with `adapter` if specified in `$ARGUMENTS`) and `solar_health_check`.
2. Report the overall health score (0–100), status (`healthy` / `degraded` / `attention_needed`), and every finding ranked by severity (`critical`, `warning`, `info`) with concrete troubleshooting recommendations.
