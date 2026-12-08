# GEMINI.md — Solar Monitor

This repository is **Solar Monitor**, a universal AI-ready home solar & battery monitoring platform with adapters for Sol-Ark, Enphase, SolarEdge, Tesla Powerwall, Fronius, and a built-in Demo simulator.

See [AGENTS.md](./AGENTS.md) for core commands, architecture, and coding rules, and [.agents/skills/solar-monitor/SKILL.md](./.agents/skills/solar-monitor/SKILL.md) for MCP tool workflows.

## Key Antigravity (AGY) Integration

- Workspace skill: `.agents/skills/solar-monitor/SKILL.md`
- Workspace rules: `.agents/rules/solar-monitor.md`
- MCP server command: `solar-monitor-mcp` (or `/path/to/venv/bin/solar-monitor-mcp`)
- Register with AGY: `agy mcp add solar-monitor /path/to/venv/bin/solar-monitor-mcp`
