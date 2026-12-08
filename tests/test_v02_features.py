"""Comprehensive tests for v0.2.0 local protocol adapters & intelligence engines.

Includes real loopback TCP socket round-trips for Modbus TCP and MQTT v3.1.1,
Home Assistant REST bridge, Open-Meteo irradiance, EV surplus advisor, TOU planner,
and system fault diagnostics.
"""

from __future__ import annotations

import socket
import struct
import threading
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from solar_monitor import advisor, database, diagnostics, irradiance, tou
from solar_monitor.adapters import (
    AuthenticationError,
    HomeAssistantAdapter,
    ModbusSolarAdapter,
    MqttSolarAdapter,
    SolarAdapterError,
)
from solar_monitor.adapters.modbus import SimpleModbusTCPClient
from solar_monitor.adapters.mqtt import SimpleMQTTReader, _encode_remaining_length, _encode_utf8
from solar_monitor.models import PowerFlow, SystemInfo

# ── 1. Modbus TCP Adapter (Real Loopback Socket + Profiles) ──────────────────


def _start_mock_modbus_server(register_map: dict[int, int]):
    """Spawn a minimal Modbus TCP FC03 responder on an ephemeral loopback port."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def serve():
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                req = conn.recv(12)
                if len(req) < 12:
                    continue
                tx_id, proto, _len, unit, fc, addr, count = struct.unpack(">HHHBBHH", req)
                if fc != 0x03:
                    continue
                if addr == 9999:
                    # Exception response 0x83, code 0x02 (Illegal Data Address)
                    pdu = struct.pack(">BB", 0x83, 0x02)
                else:
                    vals = [register_map.get(addr + i, 0) & 0xFFFF for i in range(count)]
                    pdu = struct.pack(">BB", 0x03, count * 2) + struct.pack(f">{count}H", *vals)
                mbap = struct.pack(">HHHB", tx_id, proto, len(pdu) + 1, unit)
                conn.sendall(mbap + pdu)

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return port, stop, srv


def test_modbus_tcp_real_socket_solark_deye_and_victron():
    # Sol-Ark/Deye register map (batt_w = -2400 -> charging 2400W)
    regs = {
        186: 2200,  # pv1_w
        187: 1800,  # pv2_w
        178: 1100,  # load_w
        169: 65036,  # grid_w = -500 (signed 16-bit export)
        190: 63136,  # batt_w = -2400 (charging)
        184: 78,  # soc
        108: 195,  # etoday = 19.5 kWh
        96: 54000,  # etotal = 5400.0 kWh
    }
    port, stop, srv = _start_mock_modbus_server(regs)
    try:
        adapter = ModbusSolarAdapter({"host": "127.0.0.1", "port": port, "profile": "solark_deye"})
        adapter.authenticate()
        flow = adapter.get_power_flow()
        assert flow.soc == 78.0
        assert flow.pv_power == 4000.0
        assert flow.load_power == 1100.0
        assert flow.grid_power == -500.0
        assert flow.battery_power == 2400.0
        assert flow.is_charging is True

        stats = adapter.get_energy_stats()
        assert stats.etoday == 19.5
        assert stats.etotal == 5400.0
        assert adapter.get_system_info().connection_mode == "local"

        # Modbus exception code raises SolarAdapterError
        with pytest.raises(SolarAdapterError, match="exception"):
            adapter.client.read_holding_registers(9999, 1)
    finally:
        stop.set()
        srv.close()

    # Victron profile (mocked client, positive batt_w = charging)
    v_adapter = ModbusSolarAdapter({"host": "192.168.1.50", "profile": "victron"})
    v_regs = {850: 1500, 808: 1000, 817: 900, 820: 0, 842: 1600, 843: 82}
    v_adapter.client.read_holding_registers = MagicMock(
        side_effect=lambda addr, count=1: [v_regs.get(addr, 0)]
    )
    v_flow = v_adapter.get_power_flow()
    assert v_flow.pv_power == 2500.0 and v_flow.is_charging is True and v_flow.soc == 82.0

    # SolarEdge SunSpec profile with scale factor -1 (raw 21000 * 10^-1 = 2100W)
    se_adapter = ModbusSolarAdapter({"host": "192.168.1.60", "profile": "solaredge"})
    se_regs = {40083: 21000, 40084: 65535, 40206: 0, 40210: 0, 62836: 1800, 62852: 67}
    se_adapter.client.read_holding_registers = MagicMock(
        side_effect=lambda addr, count=1: [se_regs.get(addr, 0)]
    )
    se_flow = se_adapter.get_power_flow()
    assert se_flow.pv_power == 2100.0 and se_flow.soc == 67.0 and se_flow.is_charging is True

    with pytest.raises(AuthenticationError):
        ModbusSolarAdapter({}).authenticate()
    with pytest.raises(SolarAdapterError):
        ModbusSolarAdapter({"host": "1.2.3.4", "profile": "bogus"})
    with pytest.raises(SolarAdapterError):
        SimpleModbusTCPClient.parse_read_holding_response(b"\x00\x01", 1)


# ── 2. Home Assistant Bridge Adapter ─────────────────────────────────────────


def test_homeassistant_adapter_flow_units_and_history():
    with pytest.raises(AuthenticationError):
        HomeAssistantAdapter({}).authenticate()

    adapter = HomeAssistantAdapter(
        {
            "url": "http://homeassistant.local:8123",
            "token": "ha_secret_token",
            "invert_battery_sign": "true",
        }
    )
    adapter.authenticate()

    def _resp(data, status=200):
        r = MagicMock()
        r.status_code = status
        r.json.return_value = data
        r.raise_for_status.return_value = None
        return r

    states = {
        "/api/states/sensor.solar_battery_soc": {"state": "81.5", "attributes": {"unit_of_measurement": "%"}},
        "/api/states/sensor.solar_pv_power": {"state": "4.2", "attributes": {"unit_of_measurement": "kW"}},
        "/api/states/sensor.solar_load_power": {"state": "950", "attributes": {"unit_of_measurement": "W"}},
        "/api/states/sensor.solar_battery_power": {"state": "-3.25", "attributes": {"unit_of_measurement": "kW"}},
        "/api/states/sensor.solar_grid_power": {"state": "0", "attributes": {"unit_of_measurement": "W"}},
        "/api/states/sensor.solar_energy_today": {"state": "18400", "attributes": {"unit_of_measurement": "Wh"}},
    }
    adapter.session.get = MagicMock(
        side_effect=lambda url, **kw: _resp(states[url.replace("http://homeassistant.local:8123", "")])
    )
    flow = adapter.get_power_flow()
    assert flow.soc == 81.5
    assert flow.pv_power == 4200.0
    assert flow.battery_power == 3250.0
    assert flow.is_charging is True

    stats = adapter.get_energy_stats()
    assert stats.etoday == 18.4
    assert adapter.get_system_info().connection_mode == "local"

    # Historical backfill
    adapter.session.get = MagicMock(
        return_value=_resp(
            [
                [{"entity_id": "sensor.solar_battery_soc", "state": "75", "last_changed": "2026-05-01T12:03:00Z"}],
                [{"entity_id": "sensor.solar_pv_power", "state": "3500", "last_changed": "2026-05-01T12:03:00Z"}],
                [{"entity_id": "sensor.solar_load_power", "state": "800", "last_changed": "2026-05-01T12:03:00Z"}],
            ]
        )
    )
    pts = adapter.get_historical_day("2026-05-01")
    assert len(pts) == 1 and pts[0].pv_power == 3500.0 and pts[0].soc == 75.0

    adapter.session.get = MagicMock(return_value=_resp({}, status=401))
    with pytest.raises(AuthenticationError):
        adapter.get_energy_stats()


# ── 3. MQTT / SolarAssistant Adapter (Real Loopback Broker) ──────────────────


def _build_publish(topic: str, payload: str) -> bytes:
    body = _encode_utf8(topic) + payload.encode("utf-8")
    return bytes([0x30]) + _encode_remaining_length(len(body)) + body


def test_mqtt_adapter_real_loopback_broker():
    with pytest.raises(AuthenticationError):
        MqttSolarAdapter({}).authenticate()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    stop = threading.Event()

    retained = {
        "solar_assistant/total/battery_state_of_charge/state": "88",
        "solar_assistant/inverter_1/pv_power/state": "4850",
        "solar_assistant/inverter_1/load_power/state": "1200",
        "solar_assistant/total/battery_power/state": "3650",
        "solar_assistant/inverter_1/grid_power/state": "0",
        "solar_assistant/total/pv_energy/state": "22.6",
        "solar_assistant/total/load_energy/state": "11.4",
    }

    def serve():
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.recv(256)  # CONNECT
                conn.sendall(b"\x20\x02\x00\x00")  # CONNACK OK
                conn.recv(256)  # SUBSCRIBE
                conn.sendall(b"\x90\x03\x00\x01\x00")  # SUBACK
                for t, v in retained.items():
                    conn.sendall(_build_publish(t, v))
                conn.settimeout(0.2)
                try:
                    conn.recv(64)
                except OSError:
                    pass

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        adapter = MqttSolarAdapter(
            {"host": "127.0.0.1", "port": port, "username": "u", "password": "p", "collect_seconds": 0.4}
        )
        adapter.authenticate()
        flow = adapter.get_power_flow()
        assert flow.soc == 88.0
        assert flow.pv_power == 4850.0
        assert flow.load_power == 1200.0
        assert flow.battery_power == 3650.0
        assert flow.is_charging is True

        stats = adapter.get_energy_stats()
        assert stats.etoday == 22.6 and stats.load_today_kwh == 11.4
        assert adapter.get_system_info().connection_mode == "local"

        topic, val = SimpleMQTTReader.parse_publish_payload(0x30, _encode_utf8("a/b") + b"42")
        assert topic == "a/b" and val == "42"
    finally:
        stop.set()
        srv.close()


# ── 4. Zero-Key Irradiance, Surplus Advisor, TOU Planner, Diagnostics ────────


def test_irradiance_open_meteo_and_fallback():
    assert irradiance.ghi_to_pv_watts(0, 6500) == 0.0
    assert 4000 < irradiance.ghi_to_pv_watts(1000, 6500, temp_c=25.0) < 6000

    # Unset lat/lon uses deterministic clear-sky fallback (no network)
    fb = irradiance.get_irradiance_forecast(array_peak_w=6000, hours=24, now=datetime(2026, 6, 15, 8, 0))
    assert fb.source == "clear-sky-fallback"
    assert fb.peak_pv_w > 2000
    assert len(fb.hourly) == 24

    # Mocked Open-Meteo response
    mock_r = MagicMock()
    mock_r.json.return_value = {
        "hourly": {
            "time": ["2026-06-15T10:00", "2026-06-15T11:00", "2026-06-15T12:00"],
            "shortwave_radiation": [600, 820, 950],
            "cloud_cover": [20, 10, 5],
            "temperature_2m": [24, 26, 28],
        }
    }
    with patch("solar_monitor.irradiance.requests.get", return_value=mock_r):
        live = irradiance.get_irradiance_forecast(
            latitude=37.7, longitude=-122.4, array_peak_w=6500, hours=12, now=datetime(2026, 6, 15, 10, 0)
        )
    assert live.source == "open-meteo"
    assert len(live.hourly) == 3
    assert live.peak_pv_w > 4000


def test_surplus_advisor_and_tou_planner():
    irr = irradiance.get_irradiance_forecast(array_peak_w=7000, hours=24, now=datetime(2026, 6, 15, 11, 0))

    # High surplus + high SOC -> EV Level 2 (16A = 3840W) runnable on pure solar
    res_hi = advisor.advise_solar_surplus(
        soc=90.0,
        pv_power_w=5500.0,
        load_power_w=700.0,
        requested_load_w=3840.0,
        irradiance=irr,
    )
    assert res_hi["usable_surplus_w"] == 4800.0
    assert res_hi["recommended_ev_amps_240v"] == 20
    assert res_hi["custom_load"]["can_run_now"] is True
    assert res_hi["custom_load"]["power_source"] == "pure_solar_surplus"

    # Nighttime low SOC -> defer heavy load
    res_lo = advisor.advise_solar_surplus(
        soc=40.0,
        pv_power_w=0.0,
        load_power_w=800.0,
        requested_load_w=3000.0,
        irradiance=irr,
    )
    assert res_lo["custom_load"]["can_run_now"] is False
    assert res_lo["recommended_ev_amps_240v"] == 0

    # TOU planner with low SOC + cloudy/zero PV and wide tariff spread ($0.10 off-peak vs $0.50 peak)
    plan = tou.plan_tou_schedule(
        current_soc=25.0,
        off_peak_rate=0.10,
        peak_rate=0.50,
        export_rate=0.06,
        irradiance=None,
        now=datetime(2026, 6, 15, 0, 0),
    )
    assert plan["arbitrage_profitable"] is True
    assert plan["recommended_strategy"] == "tou_arbitrage"
    assert len(plan["schedule"]) == 24
    assert plan["summary"]["estimated_24h_savings"] > 0
    assert plan["summary"]["optimized_24h_cost"] < plan["summary"]["baseline_24h_cost"]

    # High SOC + abundant solar must NEVER recommend a worse-than-baseline TOU plan
    sunny_plan = tou.plan_tou_schedule(
        current_soc=90.0,
        off_peak_rate=0.12,
        peak_rate=0.45,
        export_rate=0.08,
        irradiance=irr,
        now=datetime(2026, 6, 15, 17, 0),
    )
    assert sunny_plan["summary"]["optimized_24h_cost"] <= sunny_plan["summary"]["baseline_24h_cost"]
    assert sunny_plan["summary"]["estimated_24h_savings"] >= 0.0
    assert sunny_plan["recommended_strategy"] == "self_consumption"
    assert sunny_plan["summary"]["recommended_grid_charge_hours"] == []


def test_diagnostics_detects_all_anomalies():
    info = SystemInfo("demo", "Demo", "site-1", battery_capacity_wh=15000, safety_cutoff_pct=20)
    irr = irradiance.get_irradiance_forecast(array_peak_w=6500, hours=12, now=datetime(2026, 6, 15, 12, 0))

    # Healthy system
    healthy_flow = PowerFlow(
        soc=80.0,
        pv_power=4200.0,
        load_power=700.0,
        battery_power=3500.0,
        grid_power=0.0,
        is_charging=True,
        inverter_temp_c=38.0,
        battery_temp_c=26.0,
        timestamp=datetime(2026, 6, 15, 12, 0).isoformat(),
        adapter="demo",
    )
    ok_res = diagnostics.diagnose_system(flow=healthy_flow, info=info, irradiance=irr, now=datetime(2026, 6, 15, 12, 0))
    assert ok_res["health_score"] == 100 and ok_res["status"] == "healthy"

    # Seed flatlined SOC + high nighttime base load + 2 outage events in SQLite
    now = datetime.now()
    for i in range(12):
        ts = (now - timedelta(minutes=15 * i)).isoformat(timespec="seconds")
        database.store_reading(55.0, 200.0, 1100.0, 900.0, 0.0, False, adapter="demo", timestamp=ts)
    for night_h in (22, 23, 1, 2):
        ts = (now - timedelta(days=1)).replace(hour=night_h, minute=0, second=0).isoformat(timespec="seconds")
        database.store_reading(55.0, 0.0, 1200.0, 1200.0, 0.0, False, adapter="demo", timestamp=ts)
    database.store_reading(18.0, 0.0, 500.0, 500.0, 0.0, False, adapter="demo", timestamp="2026-04-01T04:00:00")
    database.store_reading(45.0, 1000.0, 500.0, 500.0, 0.0, True, adapter="demo", timestamp="2026-04-01T10:00:00")
    database.store_reading(17.0, 0.0, 500.0, 500.0, 0.0, False, adapter="demo", timestamp="2026-04-03T05:00:00")

    bad_flow = PowerFlow(
        soc=55.0,
        pv_power=300.0,  # Far below expected midday irradiance
        load_power=1100.0,
        battery_power=800.0,
        grid_power=0.0,
        is_charging=False,
        inverter_temp_c=74.0,
        battery_temp_c=49.0,
        timestamp=(datetime(2026, 6, 15, 12, 0) - timedelta(minutes=60)).isoformat(),
        adapter="demo",
    )
    bad_res = diagnostics.diagnose_system(flow=bad_flow, info=info, irradiance=irr, now=datetime(2026, 6, 15, 12, 0))
    codes = {f["code"] for f in bad_res["findings"]}
    assert {
        "high_battery_temp",
        "high_inverter_temp",
        "pv_underperformance",
        "stale_telemetry",
        "high_night_baseload",
        "soc_sensor_flatline",
        "recurring_cutoff_events",
    }.issubset(codes)
    assert bad_res["health_score"] < 50
    assert bad_res["status"] == "attention_needed"
