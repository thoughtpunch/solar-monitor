"""Tests for the Solar Monitor MCP server — all tools, resources, prompts, errors, stdio, and HTTP."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import LATEST_PROTOCOL_VERSION
from starlette.testclient import TestClient

from solar_monitor.mcp_server import create_mcp_server

EXPECTED_TOOLS = {
    "solar_list_adapters",
    "solar_get_system_info",
    "solar_health_check",
    "solar_get_status",
    "solar_forecast_depletion",
    "solar_forecast_overnight",
    "solar_simulate_scenario",
    "solar_get_readings",
    "solar_get_hourly_profile",
    "solar_get_daily_summary",
    "solar_analyze_outages",
    "solar_get_weather",
    "solar_get_alerts",
    "solar_backfill_history",
    "solar_get_irradiance_forecast",
    "solar_surplus_advisor",
    "solar_plan_tou",
    "solar_diagnose_system",
    "solar_set_backup_reserve",
    "solar_set_operation_mode",
}

EXPECTED_RESOURCES = {
    "solar://status/current",
    "solar://adapters",
    "solar://forecast/overnight",
    "solar://analytics/hourly-profile",
    "solar://analytics/outages",
    "solar://analytics/diagnostics",
}

EXPECTED_PROMPTS = {
    "solar_morning_briefing",
    "solar_evening_check",
    "solar_outage_postmortem",
    "solar_optimize_loads",
    "solar_surplus_check",
    "solar_tou_plan",
}


def _extract_json(result) -> dict:
    if isinstance(result, tuple):
        if len(result) > 1 and isinstance(result[1], dict):
            return result[1]
        return json.loads(result[0][0].text)
    if hasattr(result, "content"):
        return json.loads(result.content[0].text)
    if isinstance(result, list):
        return json.loads(result[0].text)
    return result


@pytest.mark.asyncio
async def test_mcp_in_process_all_tools_resources_prompts_and_validation():
    """Exercise every MCP tool, resource, prompt, and validation error in-process."""
    server = create_mcp_server(default_adapter="demo")
    assert server.name == "solar-monitor"
    # Creating a server must NOT mutate global os.environ
    assert os.getenv("SOLAR_ADAPTER") is None

    tools = await server.list_tools()
    assert EXPECTED_TOOLS.issubset({t.name for t in tools})

    resources = await server.list_resources()
    assert EXPECTED_RESOURCES.issubset({str(r.uri) for r in resources})

    prompts = await server.list_prompts()
    assert EXPECTED_PROMPTS.issubset({p.name for p in prompts})

    with (
        patch("solar_monitor.mcp_server.get_current_weather", return_value=None),
        patch("solar_monitor.mcp_server.get_tomorrow_cloud_forecast", return_value=60.0),
    ):
        adapters = _extract_json(await server.call_tool("solar_list_adapters", {}))
        assert adapters["active_adapter"] == "demo"

        sys_info = _extract_json(await server.call_tool("solar_get_system_info", {}))
        assert sys_info["adapter"] == "demo"

        health = _extract_json(await server.call_tool("solar_health_check", {}))
        assert health["adapter_health"]["healthy"] is True

        status = _extract_json(
            await server.call_tool("solar_get_status", {"include_weather": True})
        )
        assert status["simulated"] is True
        assert "power_flow" in status and "forecast" in status

        fc_live = _extract_json(await server.call_tool("solar_forecast_depletion", {}))
        assert "forecast" in fc_live

        fc_custom = _extract_json(
            await server.call_tool(
                "solar_forecast_depletion",
                {"soc": 55.0, "load_power_w": 650.0, "pv_power_w": 0.0, "cloud_cover": 85.0},
            )
        )
        assert fc_custom["inputs"]["soc"] == 55.0

        ov = _extract_json(await server.call_tool("solar_forecast_overnight", {}))
        assert "risk_level" in ov

        # Load-only scenario must NOT secretly add extra_capacity_wh
        sim_load_only = _extract_json(
            await server.call_tool("solar_simulate_scenario", {"load_delta_w": -150.0})
        )
        assert sim_load_only["parameters"]["extra_capacity_wh"] == 0.0
        assert sim_load_only["impact"]["surplus_gain_wh"] > 0

        bf = _extract_json(
            await server.call_tool(
                "solar_backfill_history",
                {"start_date": "2026-05-01", "end_date": "2026-05-01"},
            )
        )
        assert bf["records_stored"] == 288

        readings = _extract_json(
            await server.call_tool("solar_get_readings", {"hours": 24, "limit": 10})
        )
        assert readings["hours"] == 24

        hourly = _extract_json(
            await server.call_tool("solar_get_hourly_profile", {"days": 7})
        )
        assert "hourly_usage" in hourly

        daily_one = _extract_json(
            await server.call_tool("solar_get_daily_summary", {"date": "2026-05-01"})
        )
        assert daily_one["readings_count"] == 288
        assert daily_one["total_generation"] > 0

        daily_multi = _extract_json(
            await server.call_tool("solar_get_daily_summary", {"days": 7})
        )
        assert "recent_days" in daily_multi

        outages = _extract_json(
            await server.call_tool("solar_analyze_outages", {"safety_cutoff_pct": 20.0})
        )
        assert "summary" in outages

        wx = _extract_json(await server.call_tool("solar_get_weather", {}))
        assert wx["tomorrow_cloud_pct"] == 60.0

        al = _extract_json(await server.call_tool("solar_get_alerts", {"limit": 10}))
        assert "active_conditions" in al

        irr = _extract_json(
            await server.call_tool("solar_get_irradiance_forecast", {"hours": 12})
        )
        assert len(irr["hourly"]) == 12

        surp = _extract_json(
            await server.call_tool("solar_surplus_advisor", {"requested_load_w": 1500.0})
        )
        assert "usable_surplus_w" in surp and surp["custom_load"] is not None

        tou_plan = _extract_json(await server.call_tool("solar_plan_tou", {}))
        assert len(tou_plan["schedule"]) == 24

        diag = _extract_json(await server.call_tool("solar_diagnose_system", {}))
        assert "health_score" in diag

        # Control tools on demo
        dry = _extract_json(
            await server.call_tool("solar_set_backup_reserve", {"reserve_pct": 30})
        )
        assert dry["dry_run"] is True and dry["success"] is True

        live = _extract_json(
            await server.call_tool(
                "solar_set_backup_reserve", {"reserve_pct": 30, "dry_run": False}
            )
        )
        assert live["dry_run"] is False and live["new_value"] == 30

        ok_mode = _extract_json(
            await server.call_tool(
                "solar_set_operation_mode", {"mode": "backup_only", "dry_run": False}
            )
        )
        assert ok_mode["success"] is True and ok_mode["new_value"] == "backup_only"

        # Validation errors raise exceptions (which MCP surfaces as isError=True)
        with pytest.raises(Exception):
            await server.call_tool("solar_forecast_depletion", {"soc": 150.0})
        with pytest.raises(Exception):
            await server.call_tool("solar_get_daily_summary", {"date": "not-a-date"})
        with pytest.raises(Exception):
            await server.call_tool("solar_set_operation_mode", {"mode": "invalid_mode"})

        # All 5 resources
        for uri in EXPECTED_RESOURCES:
            res_items = list(await server.read_resource(uri))
            assert res_items
            content = getattr(res_items[0], "content", None) or getattr(res_items[0], "text", "")
            assert json.loads(content)

        # All 4 prompts
        for pname in EXPECTED_PROMPTS:
            prompt_res = await server.get_prompt(pname)
            assert prompt_res.messages


@pytest.mark.asyncio
async def test_mcp_stdio_full_protocol_roundtrip(tmp_path: Path):
    """Spawn the real solar_monitor.mcp_server over stdio and verify JSON-RPC & isError."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SOLAR_NO_DOTENV": "1",
        "SOLAR_ADAPTER": "demo",
        "SOLAR_DB_PATH": str(tmp_path / "mcp_test.db"),
        "SOLAR_WIDGET_DATA_PATH": str(tmp_path / "widget.json"),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "solar_monitor.mcp_server", "--adapter", "demo"],
        env=env,
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init = await session.initialize()
            server_info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
            assert server_info is not None
            assert server_info.name == "solar-monitor"

            tools_res = await session.list_tools()
            assert EXPECTED_TOOLS.issubset({t.name for t in tools_res.tools})

            resources_res = await session.list_resources()
            assert EXPECTED_RESOURCES.issubset({str(r.uri) for r in resources_res.resources})

            prompts_res = await session.list_prompts()
            assert EXPECTED_PROMPTS.issubset({p.name for p in prompts_res.prompts})

            status_res = await session.call_tool("solar_get_status", {"include_weather": False})
            assert not getattr(status_res, "is_error", getattr(status_res, "isError", False))
            status_data = json.loads(status_res.content[0].text)
            assert status_data["system"]["adapter"] == "demo"
            assert status_data["simulated"] is True

            # Wire-level isError=True for invalid mode
            bad_mode_res = await session.call_tool("solar_set_operation_mode", {"mode": "turbo_bad"})
            assert getattr(bad_mode_res, "is_error", getattr(bad_mode_res, "isError", False)) is True

            ctrl_res = await session.call_tool("solar_set_backup_reserve", {"reserve_pct": 35})
            ctrl_data = json.loads(ctrl_res.content[0].text)
            assert ctrl_data["dry_run"] is True and ctrl_data["success"] is True

            res_read = await session.read_resource("solar://adapters")
            assert len(json.loads(res_read.contents[0].text)["adapters"]) >= 6

            prompt = await session.get_prompt("solar_evening_check")
            assert prompt.messages


def test_mcp_streamable_http_initialize():
    """Verify Streamable HTTP ASGI transport initializes cleanly."""
    app = create_mcp_server("demo").streamable_http_app()
    with TestClient(app, base_url="http://127.0.0.1:8078") as client:
        r = client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": LATEST_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "0.1.0"},
                },
            },
        )
        assert r.status_code == 200
        assert "solar-monitor" in r.text
