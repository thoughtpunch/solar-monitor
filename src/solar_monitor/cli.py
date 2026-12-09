"""Unified CLI for Solar Monitor — telemetry, forecasting, MCP server, and agent setup."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

from solar_monitor import __version__, load_env
from solar_monitor.adapters import (
    SolarAdapterError,
    detect_adapter_name,
    get_adapter,
    list_adapters,
)
from solar_monitor.advisor import advise_solar_surplus
from solar_monitor.analyze import get_analysis_report, print_report
from solar_monitor.backfill import backfill as run_backfill
from solar_monitor.database import (
    get_average_nighttime_load,
    get_hourly_load_profile,
    init_db,
)
from solar_monitor.diagnostics import diagnose_system
from solar_monitor.fixtures import capture_sanitized_fixture
from solar_monitor.forecast import forecast_battery, forecast_overnight
from solar_monitor.irradiance import get_irradiance_forecast
from solar_monitor.models import InverterMode
from solar_monitor.tou import plan_tou_schedule
from solar_monitor.weather import get_tomorrow_cloud_forecast


def _mcp_command_and_args(adapter: str | None = None) -> tuple[str, list[str]]:
    """Resolve the best executable and argument vector for MCP client configs."""
    mcp_bin = shutil.which("solar-monitor-mcp")
    if mcp_bin:
        command = mcp_bin
        args: list[str] = []
    else:
        venv_bin = Path(__file__).resolve().parents[2] / "venv" / "bin" / "solar-monitor-mcp"
        if venv_bin.exists():
            command = str(venv_bin)
            args = []
        else:
            command = sys.executable
            args = ["-m", "solar_monitor.mcp_server"]

    if adapter:
        args = [*args, "--adapter", adapter]
    return command, args


def generate_mcp_config(
    client: str = "all",
    adapter: str | None = None,
) -> dict[str, Any]:
    """Generate ready-to-paste, properly shell-quoted MCP client configuration snippets."""
    command, args = _mcp_command_and_args(adapter=adapter)
    quoted_cmd = " ".join(shlex.quote(part) for part in [command, *args])

    env: dict[str, str] = {}
    if adapter:
        env["SOLAR_ADAPTER"] = adapter

    stdio_entry: dict[str, Any] = {"command": command, "args": args}
    if env:
        stdio_entry["env"] = env

    toml_lines = [
        "[mcp_servers.solar-monitor]",
        f"command = {json.dumps(command)}",
        f"args = {json.dumps(args)}",
    ]
    if adapter:
        toml_lines.extend(
            [
                "",
                "[mcp_servers.solar-monitor.env]",
                f"SOLAR_ADAPTER = {json.dumps(adapter)}",
            ]
        )

    repo_skills = Path(__file__).resolve().parents[2] / ".agents" / "skills"
    pkg_skills = Path(__file__).resolve().parent / "static" / "skills"
    skills_dir = str(repo_skills if repo_skills.is_dir() else pkg_skills)
    hermes_yaml_lines = [
        "mcp_servers:",
        "  solar-monitor:",
        f"    command: {json.dumps(command)}",
        f"    args: {json.dumps(args)}",
    ]
    if env:
        hermes_yaml_lines.append("    env:")
        for k, v in env.items():
            hermes_yaml_lines.append(f"      {k}: {json.dumps(v)}")
    hermes_yaml_lines.extend(
        [
            '    trust: "full"',
            "",
            "skills:",
            "  external_dirs:",
            f"    - {json.dumps(skills_dir)}",
        ]
    )

    configs: dict[str, Any] = {
        "claude": {
            "file": ".mcp.json",
            "cli_command": f"claude mcp add -s user solar-monitor -- {quoted_cmd}",
            "config": {"mcpServers": {"solar-monitor": stdio_entry}},
        },
        "codex": {
            "file": "~/.codex/config.toml",
            "cli_command": f"codex mcp add solar-monitor -- {quoted_cmd}",
            "toml": "\n".join(toml_lines) + "\n",
        },
        "agy": {
            "file": "~/.gemini/config/mcp_config.json",
            "cli_command": f"agy mcp add solar-monitor {quoted_cmd}",
            "config": {"mcpServers": {"solar-monitor": stdio_entry}},
        },
        "hermes": {
            "file": "~/.hermes/config.yaml",
            "yaml": "\n".join(hermes_yaml_lines) + "\n",
        },
        "cursor": {
            "file": ".cursor/mcp.json",
            "config": {"mcpServers": {"solar-monitor": stdio_entry}},
        },
    }

    if client == "all":
        return configs
    return {client: configs[client]}


def cmd_adapters(args: argparse.Namespace) -> int:
    catalog = list_adapters()
    active = detect_adapter_name()
    if args.json:
        print(json.dumps({"active_adapter": active, "adapters": catalog}, indent=2))
        return 0

    print(f"Solar Monitor v{__version__} — Supported Adapters (active: {active})\n")
    for item in catalog:
        caps = item["capabilities"]
        modes = []
        if caps["local_api"]:
            modes.append("local")
        if caps["cloud_api"]:
            modes.append("cloud")
        ctrl = "read+write" if caps["set_backup_reserve"] else "read-only"
        marker = "*" if item["name"] == active else " "
        print(
            f" {marker} {item['name']:<10} | {item['display_name']:<50} | "
            f"{'/'.join(modes):<11} | {ctrl}"
        )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    init_db()
    adapter = get_adapter(args.adapter)
    adapter.authenticate()
    flow = adapter.get_power_flow()
    stats = adapter.get_energy_stats()
    info = adapter.get_system_info()
    fc = forecast_battery(
        soc=flow.soc,
        load_power_w=flow.load_power,
        pv_power_w=flow.pv_power,
        battery_power_w=flow.battery_power,
        is_charging=flow.is_charging,
        battery_capacity_wh=info.battery_capacity_wh,
        safety_cutoff=info.safety_cutoff_pct,
    )
    payload = {
        "simulated": info.adapter == "demo",
        "system": info.to_dict(),
        "power_flow": flow.to_dict(),
        "energy_stats": stats.to_dict(),
        "forecast": fc.to_dict(),
    }
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
        return 0

    direction = "charging" if flow.is_charging else "discharging"
    print(f"[{info.display_name}] Site: {info.site_id}")
    print(
        f"  Battery SOC: {flow.soc:.1f}% ({direction} @ {flow.battery_power:.0f}W)"
    )
    print(
        f"  Solar PV:    {flow.pv_power:.0f}W | Load: {flow.load_power:.0f}W | Grid: {flow.grid_power:+.0f}W"
    )
    print(f"  Today PV:    {stats.etoday:.2f} kWh")
    print(
        f"  Risk Level:  {fc.risk_level.upper()} (est. SOC@usable: {fc.estimated_soc_at_usable:.0f}%)"
    )
    return 0


def cmd_forecast(args: argparse.Namespace) -> int:
    init_db()
    adapter = get_adapter(args.adapter)
    adapter.authenticate()
    flow = adapter.get_power_flow()
    info = adapter.get_system_info()

    if args.overnight:
        avg_load = (
            get_average_nighttime_load(adapter=info.adapter) or flow.load_power or 500.0
        )
        clouds = (
            args.clouds if args.clouds is not None else get_tomorrow_cloud_forecast()
        )
        res = forecast_overnight(
            current_soc=flow.soc,
            avg_overnight_load_w=avg_load,
            tomorrow_cloud_pct=clouds,
            battery_capacity_wh=info.battery_capacity_wh,
            safety_cutoff=info.safety_cutoff_pct,
        )
        if args.json:
            print(json.dumps(res.to_dict(), indent=2))
        else:
            print(f"Overnight Forecast ({info.adapter}):")
            print(f"  SOC now:       {res.soc_at_sunset:.1f}%")
            print(f"  SOC@usable:    {res.estimated_soc_at_10am:.1f}%")
            print(f"  Empty at:      {res.estimated_empty_time}")
            print(f"  Risk:          {res.risk_level.upper()}")
            print(f"  Action:        {res.action_needed}")
        return 0

    fc = forecast_battery(
        soc=flow.soc,
        load_power_w=flow.load_power,
        pv_power_w=flow.pv_power,
        battery_power_w=flow.battery_power,
        is_charging=flow.is_charging,
        battery_capacity_wh=info.battery_capacity_wh,
        cloud_cover=args.clouds if args.clouds is not None else 50.0,
        safety_cutoff=info.safety_cutoff_pct,
    )
    if args.json:
        print(json.dumps(fc.to_dict(), indent=2))
    else:
        print(
            f"Realtime Forecast: SOC {fc.current_soc:.1f}% | "
            f"SOC@usable {fc.estimated_soc_at_usable:.1f}% | Risk: {fc.risk_level.upper()}"
        )
    return 0


def cmd_health(args: argparse.Namespace) -> int:
    adapter = get_adapter(args.adapter)
    status = adapter.health_check()
    if args.json:
        print(json.dumps(status.to_dict(), indent=2))
    else:
        badge = "HEALTHY" if status.healthy else "UNHEALTHY"
        print(f"[{badge}] {status.adapter} ({status.connection_mode}) — {status.message}")
    return 0 if status.healthy else 1


def cmd_irradiance(args: argparse.Namespace) -> int:
    fc = get_irradiance_forecast(array_peak_w=args.peak_w, hours=args.hours)
    if args.json:
        print(json.dumps(fc.to_dict(), indent=2))
        return 0
    print(f"Solar Irradiance Forecast ({fc.source}, peak array {fc.array_peak_w:.0f}W):")
    print(f"  Remaining today: {fc.today_remaining_kwh:.2f} kWh")
    print(f"  Tomorrow total:  {fc.tomorrow_total_kwh:.2f} kWh")
    print(f"  Peak PV:         {fc.peak_pv_w:.0f}W at {fc.peak_hour or 'N/A'}")
    return 0


def cmd_surplus(args: argparse.Namespace) -> int:
    init_db()
    adapter = get_adapter(args.adapter)
    adapter.authenticate()
    flow = adapter.get_power_flow()
    info = adapter.get_system_info()
    irr = get_irradiance_forecast(hours=24)
    res = advise_solar_surplus(
        soc=flow.soc,
        pv_power_w=flow.pv_power,
        load_power_w=flow.load_power,
        battery_capacity_wh=info.battery_capacity_wh,
        target_evening_soc_pct=args.target_soc,
        safety_cutoff_pct=info.safety_cutoff_pct,
        requested_load_w=args.watts,
        requested_duration_h=args.duration,
        irradiance=irr,
    )
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Solar Surplus Advisor ({info.adapter}):")
    print(
        f"  Instant surplus: {res['instant_surplus_w']:.0f}W | "
        f"Usable (battery-safe): {res['usable_surplus_w']:.0f}W | "
        f"EV 240V: {res['recommended_ev_amps_240v']}A"
    )
    if res["custom_load"]:
        c = res["custom_load"]
        print(f"  Custom {c['watts']:.0f}W: {'RUN NOW' if c['can_run_now'] else 'DEFER'} — {c['note']}")
    return 0


def cmd_tou(args: argparse.Namespace) -> int:
    init_db()
    adapter = get_adapter(args.adapter)
    adapter.authenticate()
    flow = adapter.get_power_flow()
    info = adapter.get_system_info()
    irr = get_irradiance_forecast(hours=24)
    hist = get_hourly_load_profile(days=30, adapter=info.adapter)
    res = plan_tou_schedule(
        current_soc=flow.soc,
        battery_capacity_wh=info.battery_capacity_wh,
        safety_cutoff_pct=info.safety_cutoff_pct,
        off_peak_rate=args.off_peak,
        peak_rate=args.peak,
        export_rate=args.export_rate,
        hourly_load_w=hist if len(hist) >= 12 else None,
        irradiance=irr,
    )
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    s = res["summary"]
    print(f"24h TOU Schedule ({info.adapter}):")
    print(
        f"  24h cost: ${s['baseline_24h_cost']:.2f} -> ${s['optimized_24h_cost']:.2f} "
        f"(save ${s['estimated_24h_savings']:.2f}/day, ~${s['estimated_annual_savings']:.0f}/yr)"
    )
    print(
        f"  Pre-charge target: {s['target_precharge_soc_pct']:.0f}% | "
        f"Charge hours: {s['recommended_grid_charge_hours']}"
    )
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    init_db()
    adapter = get_adapter(args.adapter)
    adapter.authenticate()
    flow = adapter.get_power_flow()
    info = adapter.get_system_info()
    irr = get_irradiance_forecast(hours=12)
    res = diagnose_system(flow=flow, info=info, irradiance=irr)
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"System Diagnostics ({info.adapter}): {res['status'].upper()} (score {res['health_score']}/100)")
    for f in res["findings"]:
        print(f"  [{f['severity'].upper()}] {f['title']}: {f['recommendation']}")
    if not res["findings"]:
        print("  No anomalies detected.")
    return 0


def cmd_capture_fixture(args: argparse.Namespace) -> int:
    fixture = capture_sanitized_fixture(
        adapter_name=args.adapter,
        include_history=args.include_history,
    )
    rendered = json.dumps(fixture, indent=2, default=str)
    if args.output:
        out_path = Path(args.output)
        out_path.write_text(rendered + "\n", encoding="utf-8")
        print(f"Wrote sanitized fixture ({len(rendered)} bytes) to {out_path}")
    else:
        print(rendered)
    return 0


def cmd_control(args: argparse.Namespace) -> int:
    # Validate all arguments BEFORE authenticating or applying any write
    if args.reserve is None and args.mode is None:
        print("Specify --reserve <pct> and/or --mode <mode>", file=sys.stderr)
        return 2
    if args.reserve is not None and not 0.0 <= args.reserve <= 100.0:
        print("Error: --reserve must be between 0 and 100", file=sys.stderr)
        return 2
    if args.mode is not None:
        try:
            InverterMode(args.mode)
        except ValueError:
            valid = ", ".join(m.value for m in InverterMode)
            print(f"Error: invalid --mode '{args.mode}'. Valid: {valid}", file=sys.stderr)
            return 2

    adapter = get_adapter(args.adapter)
    adapter.authenticate()
    dry_run = not args.apply
    results = []
    if args.reserve is not None:
        results.append(adapter.set_backup_reserve(args.reserve, dry_run=dry_run).to_dict())
    if args.mode is not None:
        results.append(adapter.set_operation_mode(args.mode, dry_run=dry_run).to_dict())
    print(json.dumps(results, indent=2))
    return 0 if all(r["success"] for r in results) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="solar-monitor",
        description="Universal Home Solar & Battery Intelligence CLI + MCP Server",
    )
    parser.add_argument("--version", action="version", version=f"solar-monitor {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_adapters = sub.add_parser("adapters", help="List supported solar system adapters")
    p_adapters.add_argument("--json", action="store_true")

    p_status = sub.add_parser("status", help="Show live solar & battery status")
    p_status.add_argument("--adapter", default=None)
    p_status.add_argument("--json", action="store_true")

    p_fc = sub.add_parser("forecast", help="Run realtime or overnight depletion forecast")
    p_fc.add_argument("--adapter", default=None)
    p_fc.add_argument("--overnight", action="store_true")
    p_fc.add_argument("--clouds", type=float, default=None)
    p_fc.add_argument("--json", action="store_true")

    p_health = sub.add_parser("health", help="Verify adapter connectivity and auth")
    p_health.add_argument("--adapter", default=None)
    p_health.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="Start continuous solar monitoring loop")
    p_run.add_argument("--adapter", default=None)
    p_run.add_argument("--once", action="store_true", help="Run one polling cycle and exit")

    p_web = sub.add_parser("web", help="Start local web dashboard & REST API server")
    p_web.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1)")
    p_web.add_argument("--port", type=int, default=None, help="Bind port (default: 8077)")

    p_mcp = sub.add_parser("mcp", help="Run the Solar Monitor MCP server")
    p_mcp.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
    )
    p_mcp.add_argument("--adapter", default=None)
    p_mcp.add_argument("--host", default="127.0.0.1")
    p_mcp.add_argument("--port", type=int, default=8078)

    p_cfg = sub.add_parser(
        "mcp-config", help="Print MCP config snippets for Claude, Codex, AGY, Hermes, Cursor"
    )
    p_cfg.add_argument(
        "--client",
        choices=("claude", "codex", "agy", "hermes", "cursor", "all"),
        default="all",
    )
    p_cfg.add_argument("--adapter", default=None)

    p_bf = sub.add_parser("backfill", help="Backfill historical readings into SQLite")
    p_bf.add_argument("--start", required=True, help="Start date YYYY-MM-DD")
    p_bf.add_argument("--end", default=None, help="End date YYYY-MM-DD")
    p_bf.add_argument("--adapter", default=None)

    p_an = sub.add_parser("analyze", help="Analyze historical outages and risk patterns")
    p_an.add_argument("--json", action="store_true")
    p_an.add_argument("--adapter", default=None)

    p_irr = sub.add_parser("irradiance", help="Zero-key hourly solar irradiance & PV yield forecast")
    p_irr.add_argument("--peak-w", type=float, default=None, help="Solar array peak watts")
    p_irr.add_argument("--hours", type=int, default=36)
    p_irr.add_argument("--json", action="store_true")

    p_surp = sub.add_parser("surplus", help="EV & appliance solar surplus advisor")
    p_surp.add_argument("--adapter", default=None)
    p_surp.add_argument("--watts", type=float, default=None, help="Evaluate a custom appliance wattage")
    p_surp.add_argument("--duration", type=float, default=1.0, help="Run duration in hours")
    p_surp.add_argument("--target-soc", type=float, default=85.0, help="Evening battery target SOC %")
    p_surp.add_argument("--json", action="store_true")

    p_tou = sub.add_parser("tou", help="24-hour Time-of-Use tariff & battery schedule planner")
    p_tou.add_argument("--adapter", default=None)
    p_tou.add_argument("--off-peak", type=float, default=0.12, help="Off-peak import $/kWh")
    p_tou.add_argument("--peak", type=float, default=0.45, help="Peak import $/kWh")
    p_tou.add_argument("--export-rate", type=float, default=0.08, help="Export feed-in $/kWh")
    p_tou.add_argument("--json", action="store_true")

    p_diag = sub.add_parser("diagnose", help="Run automated PV, battery & telemetry diagnostics")
    p_diag.add_argument("--adapter", default=None)
    p_diag.add_argument("--json", action="store_true")

    p_ctrl = sub.add_parser("control", help="Preview or apply inverter backup/mode settings")
    p_ctrl.add_argument("--adapter", default=None)
    p_ctrl.add_argument("--reserve", type=float, default=None, help="Backup reserve % (0-100)")
    p_ctrl.add_argument(
        "--mode",
        choices=[m.value for m in InverterMode],
        default=None,
        help="Inverter operating mode",
    )
    p_ctrl.add_argument(
        "--apply",
        action="store_true",
        help="Execute live write (requires SOLAR_ALLOW_CONTROL=1 on hardware adapters)",
    )

    p_fix = sub.add_parser(
        "capture-fixture",
        help="Capture a PII-scrubbed hardware fixture JSON for community adapter testing",
    )
    p_fix.add_argument("--adapter", default=None)
    p_fix.add_argument(
        "--include-history",
        action="store_true",
        help="Also include a compact sample (up to 12 points) of today's historical intervals",
    )
    p_fix.add_argument("--output", "-o", default=None, help="Optional output JSON file path")

    return parser


def main(argv: list[str] | None = None) -> int:
    load_env()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "adapters":
            return cmd_adapters(args)
        if args.command == "status":
            return cmd_status(args)
        if args.command == "forecast":
            return cmd_forecast(args)
        if args.command == "health":
            return cmd_health(args)
        if args.command == "run":
            from solar_monitor.monitor import main as run_monitor

            return run_monitor(adapter_name=args.adapter, once=args.once)
        if args.command == "web":
            from solar_monitor.web import main as run_web

            run_web(port=args.port, host=args.host)
            return 0
        if args.command == "mcp":
            from solar_monitor.mcp_server import main as run_mcp

            mcp_argv = [
                "--transport",
                args.transport,
                "--host",
                args.host,
                "--port",
                str(args.port),
            ]
            if args.adapter:
                mcp_argv.extend(["--adapter", args.adapter])
            run_mcp(mcp_argv)
            return 0
        if args.command == "mcp-config":
            print(
                json.dumps(
                    generate_mcp_config(client=args.client, adapter=args.adapter),
                    indent=2,
                )
            )
            return 0
        if args.command == "backfill":
            result = run_backfill(args.start, args.end, adapter_name=args.adapter)
            print(json.dumps(result, indent=2))
            return 0 if result["errors"] == 0 else 1
        if args.command == "analyze":
            if args.json:
                print(
                    json.dumps(
                        get_analysis_report(adapter=args.adapter),
                        indent=2,
                        default=str,
                    )
                )
            else:
                print_report(adapter=args.adapter)
            return 0
        if args.command == "irradiance":
            return cmd_irradiance(args)
        if args.command == "surplus":
            return cmd_surplus(args)
        if args.command == "tou":
            return cmd_tou(args)
        if args.command == "diagnose":
            return cmd_diagnose(args)
        if args.command == "control":
            return cmd_control(args)
        if args.command == "capture-fixture":
            return cmd_capture_fixture(args)

        parser.print_help()
        return 0
    except (SolarAdapterError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
