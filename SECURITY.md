# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.2.x   | Yes       |
| 0.1.x   | Security fixes only |

## Safety Model for AI Agents & Inverter Control

Solar Monitor exposes hardware-connected telemetry and optional inverter control over the Model Context Protocol (MCP):

1. **Two-layer control protection:**
   - **Dry-run by default:** Every write tool (`solar_set_backup_reserve`, `solar_set_operation_mode`, and `solar-monitor control`) defaults to `dry_run=True`.
   - **Server-side opt-in gate (`SOLAR_ALLOW_CONTROL=1`):** Even if an AI agent passes `dry_run=False`, live hardware adapters refuse to execute writes unless `SOLAR_ALLOW_CONTROL=1` is explicitly enabled in the host environment. (The built-in `demo` simulator permits simulated writes for testing.)
2. **Input validation:** Backup reserve values are strictly validated to `[0, 100]` and operating modes are restricted to modes genuinely implemented by the target inverter API.
3. **Credential isolation & log redaction:** Secrets are loaded from `.env` or environment variables, never serialized into `PowerFlow.to_dict()`, `SystemInfo.to_dict()`, MCP responses, or `widget_data.json`, and query-string API keys are redacted from exception logs and health-check errors.
4. **Local-only network defaults:** Both the web dashboard (`127.0.0.1:8077`, no wildcard CORS) and Streamable HTTP MCP server (`127.0.0.1:8078`) bind to loopback by default. Do not bind either server to `0.0.0.0` or expose them to untrusted networks without placing them behind TLS and authentication.

## Reporting a Vulnerability

Please do **not** open public GitHub issues for security vulnerabilities or leaked credentials. Use GitHub Security Advisories on the repository (`Security -> Advisories -> Report a vulnerability`) with:

- A description of the vulnerability and potential impact
- Steps to reproduce or proof of concept
- Any suggested remediation

Reports will be reviewed on a best-effort basis by the maintainers.
