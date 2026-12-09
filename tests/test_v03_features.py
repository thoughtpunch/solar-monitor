"""Tests for v0.3.0 sanitized hardware fixture capture and Hermes Agent MCP config."""

from __future__ import annotations

import json
from pathlib import Path

from solar_monitor import cli, fixtures


def test_sanitize_payload_scrubs_all_pii_secrets_ids_and_ips():
    dirty = {
        "site_id": "152954",
        "dataRefreshInfo": {"plantId": 152954, "stationId": "ST-9999"},
        "site_name": "My Private Ranch",
        "email": "owner@example.com",
        "phone": "506-555-1234",
        "address": "123 Secret Mountain Rd",
        "lat": 9.26531,
        "lon": -83.79309,
        "sn": "2112189563",
        "access_token": "super-secret-oauth-token",
        "api_key": "deadbeef1234",
        "host": "192.168.1.50",
        "message": (
            "Connected to Plant 152954 (owner@example.com) at 192.168.1.50 "
            "with Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456 "
            "and ?api_key=MYSECRETKEY"
        ),
        "power_flow": {
            "soc": 89.5,
            "pv_power": 4200.0,
            "load_power": 950.0,
            "battery_temp_c": 31.4,
        },
        "nested_list": [{"mobile": "555-0000", "power_w": 360}],
    }

    clean = fixtures.sanitize_payload(dirty)
    dumped = json.dumps(clean)

    # Zero sensitive data survives
    for forbidden in (
        "152954",
        "My Private Ranch",
        "owner@example.com",
        "506-555-1234",
        "123 Secret Mountain Rd",
        "9.26531",
        "-83.79309",
        "2112189563",
        "super-secret-oauth-token",
        "deadbeef1234",
        "192.168.1.50",
        "eyJhbGciOiJIUzI1NiJ9",
        "MYSECRETKEY",
        "555-0000",
    ):
        assert forbidden not in dumped, f"Leaked sensitive value: {forbidden}"

    # Telemetry numbers remain intact for debugging & regression tests
    assert clean["power_flow"]["soc"] == 89.5
    assert clean["power_flow"]["pv_power"] == 4200.0
    assert clean["power_flow"]["battery_temp_c"] == 31.4
    assert clean["nested_list"][0]["power_w"] == 360
    assert clean["lat"] == 0.0 and clean["lon"] == 0.0


def test_capture_sanitized_fixture_and_cli_output(tmp_path: Path, capsys):
    out_file = tmp_path / "demo_fixture.json"
    rc = cli.main(
        [
            "capture-fixture",
            "--adapter",
            "demo",
            "--include-history",
            "--output",
            str(out_file),
        ]
    )
    assert rc == 0
    assert out_file.exists()
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    assert data["adapter"] == "demo"
    assert data["redacted"] is True
    assert data["system_info"]["site_id"] == "<REDACTED_ID>"
    assert "soc" in data["power_flow"]
    assert len(data["historical_day_sample"]) <= 12

    # Stdout mode also prints valid JSON
    rc2 = cli.main(["capture-fixture", "--adapter", "demo"])
    assert rc2 == 0
    captured = capsys.readouterr().out
    parsed = json.loads(captured[captured.index("{") :])
    assert parsed["adapter"] == "demo"


def test_hermes_mcp_config_generation(capsys):
    cfg = cli.generate_mcp_config(client="hermes", adapter="demo")
    assert "hermes" in cfg
    assert cfg["hermes"]["file"] == "~/.hermes/config.yaml"
    yaml_text = cfg["hermes"]["yaml"]
    assert "mcp_servers:" in yaml_text
    assert "solar-monitor:" in yaml_text
    assert 'trust: "full"' in yaml_text
    assert "SOLAR_ADAPTER" in yaml_text
    assert "external_dirs:" in yaml_text

    # Included in --client all
    all_cfg = cli.generate_mcp_config(client="all")
    assert "hermes" in all_cfg

    # CLI round-trip
    rc = cli.main(["mcp-config", "--client", "hermes"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hermes"]["file"] == "~/.hermes/config.yaml"


def test_xdg_config_dotenv_loading_for_homebrew_installs(tmp_path: Path, monkeypatch):
    from solar_monitor import load_env

    xdg_cfg = tmp_path / "xdg_config"
    env_file = xdg_cfg / "solar-monitor" / ".env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("SOLAR_TEST_BREW_VAR=from_xdg\n", encoding="utf-8")

    monkeypatch.delenv("SOLAR_NO_DOTENV", raising=False)
    monkeypatch.delenv("SOLAR_TEST_BREW_VAR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_cfg))
    monkeypatch.chdir(tmp_path)

    load_env()
    import os

    assert os.getenv("SOLAR_TEST_BREW_VAR") == "from_xdg"


def test_official_mcp_registry_manifest_matches_package_version():
    from solar_monitor import __version__

    repo_root = Path(__file__).resolve().parents[1]
    manifest = json.loads((repo_root / "server.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "io.github.thoughtpunch/solar-monitor"
    assert manifest["version"] == __version__
    pypi_pkgs = [p for p in manifest["packages"] if p["registryType"] == "pypi"]
    oci_pkgs = [p for p in manifest["packages"] if p["registryType"] == "oci"]
    assert len(pypi_pkgs) == 1 and pypi_pkgs[0]["identifier"] == "solar-monitor"
    assert pypi_pkgs[0]["version"] == __version__
    assert len(oci_pkgs) == 1 and __version__ in oci_pkgs[0]["identifier"]
