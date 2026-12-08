# Slash Commands & AI Agent Workflows

Solar Monitor ships first-class slash commands and reusable agent skills for **Claude Code**, **Antigravity (AGY)**, and **OpenAI Codex**.

## Slash Commands (Claude Code `.claude/commands/`)

| Command | Arguments | Workflow |
|---------|-----------|----------|
| `/solar-status` | `[adapter]` | Live SOC%, PV/load/battery/grid flows, weather, active alerts, and realtime depletion risk. |
| `/solar-forecast` | `[adapter \| clouds]` | Overnight survival audit; automatically models `-150W` and `-300W` load cuts if at risk. |
| `/solar-outages` | `[safety_cutoff_pct]` | Detects past cutoff outages, evening-before causes, safe 6pm SOC threshold, and `+5kWh` battery simulation. |
| `/solar-optimize` | `[days]` | Audits 30-day hourly consumption to shift EV, laundry, dishwasher, and HVAC into peak PV hours (10am–3pm). |
| `/solar-simulate` | `<what-if params>` | Compares baseline vs modified scenario (extra battery kWh, load reduction W, cloudy weather %). |
| `/solar-control` | `<reserve \| mode> [--apply]` | Previews backup reserve or inverter mode changes in dry-run mode before applying to live hardware. |

## Antigravity (AGY) Integration

Antigravity automatically discovers workspace customizations in `.agents/`:

- **Skill:** `.agents/skills/solar-monitor/SKILL.md` — teaches AGY all 16 MCP tools, diagnostics, forecasting, and safe control rules.
- **Rule:** `.agents/rules/solar-monitor.md` — enforces adapter sign conventions, dry-run safety, and test hygiene.
- **Plugin:** `.agents/plugins/solar-monitor/plugin.json` & `mcp_config.json`.
- **Project Instructions:** `GEMINI.md` and `AGENTS.md`.

## OpenAI Codex Integration

Codex reads `AGENTS.md` automatically at session start and discovers all 16 MCP tools + 4 MCP prompts once registered via:

```bash
codex mcp add solar-monitor -- /path/to/solar_monitor/venv/bin/solar-monitor-mcp
```

Example natural-language prompts that work across Claude, Codex, and AGY:

- *"Check my solar status and tell me if we can run the dryer right now."*
- *"Will my battery make it through tonight if tomorrow is 90% cloudy?"*
- *"Simulate adding 5kWh of battery vs cutting 200W of overnight load."*
- *"Analyze our past outages and tell me what 6pm SOC threshold we should alert on."*
- *"Preview setting my backup reserve to 35% in dry-run mode."*
