---
name: solar-diagnose
description: "Run automated solar & battery fault diagnostics (PV underperformance, phantom night loads, sensor flatlines, thermals)."
---

Run a comprehensive solar & battery health diagnostic using the `solar-monitor` MCP server:

1. Call `solar_diagnose_system` (with `adapter` if specified in `<user-provided arguments>`) and `solar_health_check`.
2. Report the overall health score (0–100), status (`healthy` / `degraded` / `attention_needed`), and every finding ranked by severity (`critical`, `warning`, `info`) with concrete troubleshooting recommendations.
