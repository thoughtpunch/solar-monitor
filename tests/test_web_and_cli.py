"""Tests for the web dashboard/REST API server (including security & /robots.txt) and CLI."""

from __future__ import annotations

import http.client
import json
import threading
import urllib.error
import urllib.request

from solar_monitor import cli, web
from solar_monitor.adapters import DemoSolarAdapter
from solar_monitor.monitor import check_battery


def test_web_api_security_and_robots_txt():
    demo = DemoSolarAdapter()
    check_battery(demo, send_alerts=False, write_widget=True)

    server = web.ReusableThreadingHTTPServer(("127.0.0.1", 0), web.SolarAPIHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base = f"http://127.0.0.1:{port}"
    try:
        # Dashboard HTML includes animated live power-flow SVG
        with urllib.request.urlopen(f"{base}/") as r:
            assert r.status == 200
            html = r.read().decode()
            assert "Solar Monitor" in html
            assert "flow-svg" in html

        # robots.txt must disallow all crawlers
        with urllib.request.urlopen(f"{base}/robots.txt") as r:
            assert r.status == 200
            body = r.read().decode()
            assert "User-agent: *" in body
            assert "Disallow: /" in body

        # HEAD /.env must return 404 (never leak local files)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("HEAD", "/.env")
        head_resp = conn.getresponse()
        assert head_resp.status == 404
        conn.close()

        # JSON endpoints must NOT send wildcard CORS
        with urllib.request.urlopen(f"{base}/api/current") as r:
            assert r.status == 200
            assert r.headers.get("Access-Control-Allow-Origin") is None
            cur = json.loads(r.read().decode())
            assert cur["adapter"] == "demo"

        with urllib.request.urlopen(f"{base}/api/adapters") as r:
            assert r.status == 200
            adapters = json.loads(r.read().decode())
            assert len(adapters["adapters"]) >= 6

        with urllib.request.urlopen(f"{base}/api/health") as r:
            assert r.status == 200
            health = json.loads(r.read().decode())
            assert health["status"] == "ok"
            assert "db_path" not in health["database"]

        for endpoint in (
            "/api/readings",
            "/api/readings/12",
            "/api/hourly",
            "/api/peak",
            "/api/summary",
            "/api/weather",
            "/api/alerts",
            "/api/outages",
            "/api/irradiance",
            "/api/surplus",
            "/api/tou",
            "/api/diagnostics",
        ):
            with urllib.request.urlopen(f"{base}{endpoint}") as r:
                assert r.status == 200
                assert json.loads(r.read().decode()) is not None

        # Invalid or out-of-cap hours -> 400
        for bad in ("/api/readings/notanumber", "/api/readings/0", "/api/readings/9999"):
            try:
                urllib.request.urlopen(f"{base}{bad}")
                assert False, f"Expected 400 for {bad}"
            except urllib.error.HTTPError as exc:
                assert exc.code == 400

        # Unknown route -> 404
        try:
            urllib.request.urlopen(f"{base}/does-not-exist")
            assert False, "Expected 404"
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_cli_commands_and_compound_control_validation(capsys):
    assert cli.main(["adapters", "--json"]) == 0
    adapters_out = json.loads(capsys.readouterr().out)
    assert len(adapters_out["adapters"]) >= 6

    assert cli.main(["adapters"]) == 0
    assert "solark" in capsys.readouterr().out

    assert cli.main(["status", "--adapter", "demo", "--json"]) == 0
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["system"]["adapter"] == "demo"
    assert status_out["simulated"] is True

    assert cli.main(["status", "--adapter", "demo"]) == 0
    assert "Battery SOC" in capsys.readouterr().out

    assert cli.main(["forecast", "--adapter", "demo", "--json"]) == 0
    assert "risk_level" in json.loads(capsys.readouterr().out)

    assert cli.main(["forecast", "--adapter", "demo", "--overnight", "--clouds", "80", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["tomorrow_cloud_pct"] == 80.0

    assert cli.main(["health", "--adapter", "demo", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["healthy"] is True

    assert cli.main(["run", "--adapter", "demo", "--once"]) == 0
    assert cli.main(["backfill", "--adapter", "demo", "--start", "2026-05-01", "--end", "2026-05-01"]) == 0
    bf_out = json.loads(capsys.readouterr().out)
    assert bf_out["records_stored"] == 288

    # Re-running same backfill returns 0 newly stored records
    assert cli.main(["backfill", "--adapter", "demo", "--start", "2026-05-01", "--end", "2026-05-01"]) == 0
    assert json.loads(capsys.readouterr().out)["records_stored"] == 0

    assert cli.main(["analyze", "--json"]) == 0
    assert "summary" in json.loads(capsys.readouterr().out)

    assert cli.main(["irradiance", "--hours", "12", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["hourly"]) == 12

    assert cli.main(["surplus", "--adapter", "demo", "--watts", "1500", "--json"]) == 0
    assert "usable_surplus_w" in json.loads(capsys.readouterr().out)

    assert cli.main(["tou", "--adapter", "demo", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["schedule"]) == 24

    assert cli.main(["diagnose", "--adapter", "demo", "--json"]) == 0
    assert "health_score" in json.loads(capsys.readouterr().out)

    # Control validation: missing args or out-of-range reserve exits 2 before auth
    assert cli.main(["control", "--adapter", "demo"]) == 2
    assert cli.main(["control", "--adapter", "demo", "--reserve", "150"]) == 2

    # Control dry-run & live on demo
    assert cli.main(["control", "--adapter", "demo", "--reserve", "30", "--mode", "backup_only"]) == 0
    ctrl_out = json.loads(capsys.readouterr().out)
    assert all(r["dry_run"] is True and r["success"] is True for r in ctrl_out)

    assert cli.main(["control", "--adapter", "demo", "--reserve", "30", "--apply"]) == 0
    ctrl_live = json.loads(capsys.readouterr().out)
    assert ctrl_live[0]["dry_run"] is False and ctrl_live[0]["success"] is True

    # MCP config generation for all clients
    assert cli.main(["mcp-config", "--client", "all", "--adapter", "demo"]) == 0
    cfg_out = json.loads(capsys.readouterr().out)
    assert set(cfg_out.keys()) == {"claude", "codex", "agy", "hermes", "cursor"}
    assert "claude mcp add -s user" in cfg_out["claude"]["cli_command"]
    assert "codex mcp add" in cfg_out["codex"]["cli_command"]
    assert "agy mcp add solar-monitor " in cfg_out["agy"]["cli_command"]
