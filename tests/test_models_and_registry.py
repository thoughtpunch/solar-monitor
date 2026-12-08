"""Tests for normalized models, BaseSolarAdapter, and the adapter registry."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from solar_monitor.adapters import (
    BaseSolarAdapter,
    DemoSolarAdapter,
    SolarAdapterError,
    UnsupportedOperationError,
    detect_adapter_name,
    get_adapter,
    list_adapters,
    redact_secrets,
    register_adapter,
    resolve_adapter_name,
    unregister_adapter,
)
from solar_monitor.adapters import registry as reg_mod
from solar_monitor.models import (
    AdapterCapabilities,
    AdapterConfigField,
    ControlActionResult,
    EnergyStats,
    HealthStatus,
    HistoricalPoint,
    InverterMode,
    PowerFlow,
    SystemInfo,
)


def test_models_serialization_and_aliases():
    flow = PowerFlow(
        soc=78.5,
        pv_power=3400.0,
        load_power=950.0,
        battery_power=2450.0,
        grid_power=0.0,
        is_charging=True,
        adapter="solark",
        site_id="12345",
        raw={"secret_debug": 1},
    )
    assert flow.to_battery is True
    public = flow.to_dict()
    assert "raw" not in public
    assert public["soc"] == 78.5
    with_raw = flow.to_dict(include_raw=True)
    assert with_raw["raw"] == {"secret_debug": 1}

    stats = EnergyStats(etoday=15.2, emonth=320.0, eyear=4200.0, etotal=12500.0)
    assert stats.to_dict()["etoday"] == 15.2

    caps = AdapterCapabilities(realtime_flow=True, set_backup_reserve=True)
    info = SystemInfo(
        adapter="demo",
        display_name="Demo",
        site_id="s1",
        capabilities=caps,
    )
    assert info.to_dict()["capabilities"]["set_backup_reserve"] is True

    pt = HistoricalPoint("2026-05-01T12:00:00", 80.0, 4000.0, 800.0, 3200.0, 0.0, True)
    assert pt.to_dict()["is_charging"] is True

    ctrl = ControlActionResult(True, "demo", "set_backup_reserve", True, "ok", 20, 30)
    assert ctrl.to_dict()["new_value"] == 30

    health = HealthStatus(True, "demo", "simulated", latency_ms=1.2)
    assert health.to_dict()["healthy"] is True

    cfg = AdapterConfigField("API_KEY", "Secret key", required=True, secret=True)
    assert cfg.to_dict()["secret"] is True

    assert "REDACTED" in redact_secrets("https://example.com?api_key=abc123&appid=xyz")
    assert "abc123" not in redact_secrets("https://example.com?api_key=abc123&appid=xyz")


def test_registry_list_and_aliases():
    adapters = list_adapters()
    names = [a["name"] for a in adapters]
    assert names[:9] == [
        "solark",
        "enphase",
        "solaredge",
        "tesla",
        "fronius",
        "modbus",
        "homeassistant",
        "mqtt",
        "demo",
    ]

    assert resolve_adapter_name("sol-ark") == "solark"
    assert resolve_adapter_name("mysolark") == "solark"
    assert resolve_adapter_name("envoy") == "enphase"
    assert resolve_adapter_name("powerwall") == "tesla"
    assert resolve_adapter_name("gen24") == "fronius"
    assert resolve_adapter_name("sunspec") == "modbus"
    assert resolve_adapter_name("ha") == "homeassistant"
    assert resolve_adapter_name("solar-assistant") == "mqtt"
    assert resolve_adapter_name("simulator") == "demo"

    with pytest.raises(SolarAdapterError):
        resolve_adapter_name("nonexistent-brand")


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, "demo"),
        ({"SOLAR_ADAPTER": "fronius"}, "fronius"),
        ({"SOLAR_ADAPTER": "powerwall"}, "tesla"),
        ({"SOLARK_USERNAME": "a@b.com", "SOLARK_PASSWORD": "pw"}, "solark"),
        ({"ENPHASE_LOCAL_HOST": "envoy.local"}, "enphase"),
        # Incomplete Enphase cloud credentials must NOT auto-select enphase
        ({"ENPHASE_API_KEY": "k", "ENPHASE_SYSTEM_ID": "1"}, "demo"),
        (
            {"ENPHASE_API_KEY": "k", "ENPHASE_ACCESS_TOKEN": "t", "ENPHASE_SYSTEM_ID": "1"},
            "enphase",
        ),
        ({"SOLAREDGE_API_KEY": "k", "SOLAREDGE_SITE_ID": "2"}, "solaredge"),
        ({"TESLA_GATEWAY_IP": "192.168.1.50"}, "tesla"),
        ({"TESLA_ACCESS_TOKEN": "tok", "TESLA_SITE_ID": "99"}, "tesla"),
        ({"FRONIUS_HOST": "192.168.1.100"}, "fronius"),
        # Incomplete Fronius cloud credentials must NOT auto-select fronius
        ({"FRONIUS_ACCESS_KEY_ID": "k", "FRONIUS_PV_SYSTEM_ID": "u"}, "demo"),
        (
            {
                "FRONIUS_ACCESS_KEY_ID": "k",
                "FRONIUS_ACCESS_KEY_VALUE": "v",
                "FRONIUS_PV_SYSTEM_ID": "u",
            },
            "fronius",
        ),
        ({"MODBUS_HOST": "192.168.1.120"}, "modbus"),
        ({"HA_URL": "http://ha.local:8123", "HA_TOKEN": "tok"}, "homeassistant"),
        ({"MQTT_HOST": "192.168.1.90"}, "mqtt"),
    ],
)
def test_detect_adapter_name(monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected: str):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert detect_adapter_name() == expected


def test_register_unregister_and_entrypoint_discovery():
    class MinimalAdapter(BaseSolarAdapter):
        name = "minimal_test"
        display_name = "Minimal Test"
        capabilities = AdapterCapabilities(realtime_flow=True, set_backup_reserve=False)

        def authenticate(self) -> None:
            self._authenticated = True

        def get_power_flow(self) -> PowerFlow:
            return PowerFlow(50, 1000, 500, 500, 0, True, adapter=self.name)

        def get_energy_stats(self) -> EnergyStats:
            return EnergyStats(etoday=5.0)

        def get_system_info(self) -> SystemInfo:
            return SystemInfo(self.name, self.display_name, "m1")

    register_adapter("minimal_test", MinimalAdapter, aliases=["mini"])
    try:
        inst = get_adapter("mini")
        assert isinstance(inst, MinimalAdapter)

        with pytest.raises(UnsupportedOperationError):
            inst.get_historical_day("2026-05-01")

        res = inst.set_backup_reserve(30, dry_run=True)
        assert res.success is False
        assert "does not support" in res.message

        mode_res = inst.set_operation_mode(InverterMode.BACKUP_ONLY, dry_run=True)
        assert mode_res.success is False

        with pytest.raises(ValueError):
            inst.set_backup_reserve(120)

        health = inst.health_check()
        assert health.healthy is True
    finally:
        unregister_adapter("minimal_test")

    assert "minimal_test" not in [a["name"] for a in list_adapters()]

    with pytest.raises(ValueError):
        unregister_adapter("solark")

    with pytest.raises(TypeError):
        register_adapter("bad", object)  # type: ignore[arg-type]

    # Verify entry-point discovery loads custom plugin and refuses to overwrite built-in
    ep_custom = MagicMock()
    ep_custom.name = "victron_ep"
    ep_custom.load.return_value = MinimalAdapter

    ep_builtin = MagicMock()
    ep_builtin.name = "solark"
    ep_builtin.load.return_value = MinimalAdapter

    reg_mod._plugins_loaded = False
    try:
        with patch("solar_monitor.adapters.registry.metadata.entry_points", return_value=[ep_custom, ep_builtin]):
            reg_mod._load_entrypoint_plugins()
            assert resolve_adapter_name("victron_ep") == "victron_ep"
            assert reg_mod._ADAPTERS["solark"] is not MinimalAdapter
    finally:
        unregister_adapter("victron_ep")
        reg_mod._plugins_loaded = True


def test_base_adapter_historical_range_and_health_secret_redaction():
    demo = DemoSolarAdapter()
    pts = demo.get_historical_range("2026-05-01", "2026-05-02")
    assert len(pts) == 288 * 2

    with pytest.raises(ValueError):
        demo.get_historical_range("2026-05-05", "2026-05-01")

    class BrokenAdapter(DemoSolarAdapter):
        def authenticate(self) -> None:
            raise RuntimeError("HTTP 403 for https://api.example.com?api_key=TOPSECRET99")

    h = BrokenAdapter().health_check()
    assert h.healthy is False
    assert "TOPSECRET99" not in h.message
    assert "REDACTED" in h.message
