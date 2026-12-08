"""Comprehensive mocked unit tests for all 6 solar system adapters."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from solar_monitor.adapters import (
    AuthenticationError,
    DemoSolarAdapter,
    EnphaseAdapter,
    FroniusAdapter,
    SolarAdapterError,
    SolarEdgeAdapter,
    SolArkAdapter,
    TeslaAdapter,
    UnsupportedOperationError,
)
from solar_monitor.models import InverterMode


def _mock_resp(json_data: Any, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data
    resp.raise_for_status.return_value = None
    if status_code >= 400:
        import requests

        resp.raise_for_status.side_effect = requests.HTTPError(
            f"HTTP {status_code} for https://api.example.com?api_key=LEAKME"
        )
    return resp


class TestSolArkAdapter:
    def test_auth_flow_stats_backfill_and_control(self, monkeypatch):
        adapter = SolArkAdapter(
            {
                "username": "user@example.com",
                "password": "secret",
                "plant_id": "12345",
                "inverter_sn": "SN999",
            }
        )
        adapter.session.post = MagicMock(
            return_value=_mock_resp(
                {"code": 0, "data": {"access_token": "tok123", "expires_in": 3600}}
            )
        )
        adapter.authenticate()
        assert adapter._authenticated is True
        assert adapter.session.headers["authorization"] == "Bearer tok123"

        # Power flow: string "false" for toBat must be parsed as False, 0.0 pvPower preserved
        adapter.session.request = MagicMock(
            return_value=_mock_resp(
                {
                    "code": 0,
                    "data": {
                        "soc": 84,
                        "pvPower": 0,
                        "pv_power": 9999,
                        "loadOrEpsPower": 900,
                        "battPower": 900,
                        "gridOrMeterPower": 500,
                        "toBat": "false",
                        "toGrid": "true",
                        "existsGrid": True,
                        "genPower": 0,
                    },
                }
            )
        )
        flow = adapter.get_power_flow()
        assert flow.soc == 84.0
        assert flow.pv_power == 0.0
        assert flow.is_charging is False
        assert flow.grid_power == -500.0

        # Energy stats
        adapter.session.request = MagicMock(
            return_value=_mock_resp(
                {"code": 0, "data": {"etoday": 21.4, "emonth": 410, "eyear": 5100, "etotal": 15200}}
            )
        )
        stats = adapter.get_energy_stats()
        assert stats.etoday == 21.4
        assert stats.etotal == 15200.0

        # System info reports None for unread reserve/mode (no invented values)
        info = adapter.get_system_info()
        assert info.adapter == "solark"
        assert info.backup_reserve_pct is None
        assert info.operation_mode is None

        # Historical day: negative battery value = charging, kW unit scaling supported
        adapter.session.request = MagicMock(
            return_value=_mock_resp(
                {
                    "code": 0,
                    "data": {
                        "infos": [
                            {"label": "PV", "unit": "kW", "records": [{"time": "12:00", "value": 3.5}]},
                            {"label": "Load", "unit": "W", "records": [{"time": "12:00", "value": 700}]},
                            {"label": "Battery", "unit": "W", "records": [{"time": "12:00", "value": -2800}]},
                            {"label": "Grid", "unit": "W", "records": [{"time": "12:00", "value": 0}]},
                            {"label": "SOC", "records": [{"time": "12:00", "value": 75}]},
                        ]
                    },
                }
            )
        )
        pts = adapter.get_historical_day("2026-05-01")
        assert len(pts) == 1
        assert pts[0].pv_power == 3500.0
        assert pts[0].soc == 75.0
        assert pts[0].is_charging is True

        # Dry-run references cap1 consistently
        dry = adapter.set_backup_reserve(35, dry_run=True)
        assert dry.success is True and dry.dry_run is True and "cap1" in dry.message

        # Live write blocked without SOLAR_ALLOW_CONTROL=1
        blocked = adapter.set_backup_reserve(35, dry_run=False)
        assert blocked.success is False and "SOLAR_ALLOW_CONTROL" in blocked.message

        # Live write succeeds with SOLAR_ALLOW_CONTROL=1 and sends exact cap1 payload
        monkeypatch.setenv("SOLAR_ALLOW_CONTROL", "1")
        adapter.session.request = MagicMock(return_value=_mock_resp({"code": 0, "data": {}}))
        live = adapter.set_backup_reserve(35, dry_run=False)
        assert live.success is True and live.dry_run is False and live.new_value == 35
        _, kwargs = adapter.session.request.call_args
        assert kwargs["json"] == {"sn": "SN999", "cap1": "35"}

        # Unsupported off_grid explicitly rejected
        off_res = adapter.set_operation_mode("off_grid", dry_run=True)
        assert off_res.success is False

        # Mode switch sends full flag set (clears prior TOU flag)
        mode_live = adapter.set_operation_mode(InverterMode.SELF_CONSUMPTION, dry_run=False)
        assert mode_live.success is True
        _, mode_kwargs = adapter.session.request.call_args
        assert mode_kwargs["json"]["peakAndVallery"] == "0"
        assert mode_kwargs["json"]["sdChargeOn"] == "0"

    def test_solark_errors_and_401_reauth(self):
        with pytest.raises(AuthenticationError):
            SolArkAdapter({}).authenticate()

        adapter = SolArkAdapter({"username": "u", "password": "p", "plant_id": "1"})
        adapter.session.post = MagicMock(
            return_value=_mock_resp({"code": 1001, "msg": "Bad password"})
        )
        with pytest.raises(AuthenticationError):
            adapter.authenticate()

        adapter.session.post = MagicMock(
            return_value=_mock_resp({"code": 0, "data": {"access_token": "newtok", "expires_in": 3600}})
        )
        adapter.authenticate()
        adapter.session.request = MagicMock(
            side_effect=[
                _mock_resp({}, status_code=401),
                _mock_resp({"code": 0, "data": {"etoday": 5.0}}),
            ]
        )
        assert adapter.get_energy_stats().etoday == 5.0

        # Missing inverter SN fails even on dry_run (never false-positive preview)
        res = adapter.set_backup_reserve(30, dry_run=True)
        assert res.success is False and "SOLARK_INVERTER_SN" in res.message

        mode_res = adapter.set_operation_mode("backup_only", dry_run=True)
        assert mode_res.success is False

        adapter.session.request = MagicMock(
            return_value=_mock_resp({"code": 500, "msg": "Server busy"})
        )
        with pytest.raises(SolarAdapterError):
            adapter.get_energy_stats()


class TestEnphaseAdapter:
    def test_enphase_local_gateway_inactive_eim_and_iq_battery(self):
        adapter = EnphaseAdapter(
            {"local_host": "https://envoy.local", "local_token": "jwt", "verify_ssl": "false"}
        )
        adapter.authenticate()
        assert adapter.is_local is True
        assert adapter.get_capabilities().historical_backfill is False

        # activeCount=0 eim meter must NOT overwrite valid inverter PV; IQ Battery fetched from ensemble
        adapter.session.get = MagicMock(
            side_effect=[
                _mock_resp(
                    {
                        "production": [
                            {"type": "eim", "activeCount": 0, "wNow": 0, "whToday": 0},
                            {"type": "inverters", "activeCount": 12, "wNow": 3800, "whToday": 18500, "whLifetime": 12400000},
                        ],
                        "consumption": [
                            {"measurementType": "total-consumption", "activeCount": 1, "wNow": 1200, "whToday": 9400},
                            {"measurementType": "net-consumption", "activeCount": 1, "wNow": -2600},
                        ],
                        "storage": [],
                    }
                ),
                _mock_resp(
                    [
                        {"type": "ENCHARGE", "devices": [{"percentFull": 70}, {"percentFull": 74}]}
                    ]
                ),
            ]
        )
        flow = adapter.get_power_flow()
        assert flow.pv_power == 3800.0
        assert flow.soc == 72.0
        assert flow.load_power == 1200.0
        assert flow.grid_power == -2600.0

        # Local energy stats also ignore inactive eim and read inverters + consumption
        adapter.session.get = MagicMock(
            return_value=_mock_resp(
                {
                    "production": [
                        {"type": "eim", "activeCount": 0, "whToday": 0, "whLifetime": 0},
                        {"type": "inverters", "activeCount": 12, "whToday": 18500, "whLifetime": 12400000},
                    ],
                    "consumption": [
                        {"measurementType": "total-consumption", "activeCount": 1, "whToday": 9400}
                    ],
                }
            )
        )
        stats = adapter.get_energy_stats()
        assert stats.etoday == 18.5 and stats.load_today_kwh == 9.4

        with pytest.raises(UnsupportedOperationError):
            adapter.get_historical_day("2026-05-01")

    def test_enphase_cloud_v4_key_header_and_net_battery(self):
        with pytest.raises(AuthenticationError):
            EnphaseAdapter({}).authenticate()

        adapter = EnphaseAdapter(
            {"api_key": "en_secret", "access_token": "tok", "system_id": "98765"}
        )
        adapter.authenticate()
        adapter.session.get = MagicMock(
            side_effect=[
                _mock_resp({"current_power": 2500, "battery_soc": 64}),
                _mock_resp(
                    {
                        "intervals": [
                            {
                                "soc": {"percent": 65},
                                "charge": {"enwh": 300},
                                "discharge": {"enwh": 50},
                            }
                        ]
                    }
                ),
                _mock_resp({"intervals": [{"enwh": 200}]}),
            ]
        )
        flow = adapter.get_power_flow()
        assert flow.soc == 65.0
        assert flow.pv_power == 2500.0
        assert flow.load_power == 800.0
        # Net battery = (300 - 50) * 4 = 1000W charging
        assert flow.battery_power == 1000.0
        assert flow.is_charging is True
        # API key passed via header, not URL query
        _, first_kwargs = adapter.session.get.call_args_list[0]
        assert first_kwargs["headers"]["key"] == "en_secret"

        adapter.session.get = MagicMock(
            return_value=_mock_resp({"energy_today": 14200, "energy_lifetime": 9000000})
        )
        assert adapter.get_energy_stats().etoday == 14.2

        adapter.session.get = MagicMock(
            return_value=_mock_resp({"intervals": [{"end_at": 1777636800, "powr": 3100}]})
        )
        pts = adapter.get_historical_day("2026-05-01")
        assert len(pts) == 1 and pts[0].pv_power == 3100.0


class TestSolarEdgeAdapter:
    def test_solaredge_flow_overview_backfill_and_redaction(self):
        with pytest.raises(AuthenticationError):
            SolarEdgeAdapter({}).authenticate()

        adapter = SolarEdgeAdapter({"api_key": "LEAKME", "site_id": "445566"})
        adapter.authenticate()

        adapter.session.get = MagicMock(
            return_value=_mock_resp(
                {
                    "siteCurrentPowerFlow": {
                        "unit": "kW",
                        "GRID": {"status": "Active", "currentPower": 0.6},
                        "LOAD": {"status": "Active", "currentPower": 1.1},
                        "PV": {"status": "Active", "currentPower": 4.2},
                        "STORAGE": {"status": "Charging", "currentPower": 2.5, "chargeLevel": 68},
                        "connections": [
                            {"from": "PV", "to": "LOAD"},
                            {"from": "PV", "to": "STORAGE"},
                            {"from": "PV", "to": "GRID"},
                        ],
                    }
                }
            )
        )
        flow = adapter.get_power_flow()
        assert flow.soc == 68.0
        assert flow.pv_power == 4200.0
        assert flow.grid_power == -600.0

        adapter.session.get = MagicMock(
            return_value=_mock_resp(
                {
                    "overview": {
                        "lastDayData": {"energy": 22500},
                        "lastMonthData": {"energy": 510000},
                        "lastYearData": {"energy": 6100000},
                        "lifeTimeData": {"energy": 18200000},
                    }
                }
            )
        )
        assert adapter.get_energy_stats().etoday == 22.5

        adapter.session.get = MagicMock(
            return_value=_mock_resp(
                {
                    "powerDetails": {
                        "unit": "kW",
                        "meters": [
                            {"type": "Production", "values": [{"date": "2026-05-01 12:00:00", "value": 3.6}]},
                            {"type": "Consumption", "values": [{"date": "2026-05-01 12:00:00", "value": 0.9}]},
                            {"type": "FeedIn", "values": [{"date": "2026-05-01 12:00:00", "value": 2.7}]},
                        ],
                    }
                }
            )
        )
        pts = adapter.get_historical_day("2026-05-01")
        assert len(pts) == 1
        assert pts[0].pv_power == 3600.0
        assert pts[0].grid_power == -2700.0

        # HTTP 500 redacts api_key from error text
        adapter.session.get = MagicMock(return_value=_mock_resp({}, status_code=500))
        with pytest.raises(SolarAdapterError) as exc_info:
            adapter.get_energy_stats()
        assert "LEAKME" not in str(exc_info.value)
        assert "REDACTED" in str(exc_info.value)

        adapter.session.get = MagicMock(return_value=_mock_resp({}, status_code=403))
        with pytest.raises(AuthenticationError):
            adapter.get_energy_stats()


class TestTeslaAdapter:
    def test_tesla_cloud_and_safe_control(self, monkeypatch):
        with pytest.raises(AuthenticationError):
            TeslaAdapter({}).authenticate()

        adapter = TeslaAdapter({"access_token": "t_tok", "site_id": "990011"})
        adapter.authenticate()

        adapter.session.request = MagicMock(
            return_value=_mock_resp(
                {
                    "response": {
                        "percentage_charged": 81.5,
                        "solar_power": 5100,
                        "load_power": 1400,
                        "battery_power": -3700,
                        "grid_power": 0,
                        "grid_status": "Active",
                    }
                }
            )
        )
        flow = adapter.get_power_flow()
        assert flow.soc == 81.5 and flow.is_charging is True

        adapter.session.request = MagicMock(
            return_value=_mock_resp(
                {
                    "response": {
                        "time_series": [
                            {
                                "solar_energy_exported": 19500,
                                "grid_energy_imported": 1200,
                                "grid_energy_exported_from_solar": 4000,
                                "consumer_energy_imported_from_solar": 10000,
                                "consumer_energy_imported_from_battery": 5000,
                                "consumer_energy_imported_from_grid": 1200,
                            }
                        ]
                    }
                }
            )
        )
        stats = adapter.get_energy_stats()
        assert stats.etoday == 19.5 and stats.load_today_kwh == 16.2

        adapter.session.request = MagicMock(
            return_value=_mock_resp(
                {
                    "response": {
                        "time_series": [
                            {
                                "timestamp": "2026-05-01T13:00:00-06:00",
                                "solar_power": 4000,
                                "battery_power": -2500,
                                "grid_power": -200,
                            }
                        ]
                    }
                }
            )
        )
        pts = adapter.get_historical_day("2026-05-01")
        assert len(pts) == 1 and pts[0].is_charging is True

        # Unsupported modes explicitly rejected (no fake success)
        assert adapter.set_operation_mode("off_grid", dry_run=True).success is False
        assert adapter.set_operation_mode("grid_charge", dry_run=True).success is False

        # Supported mode dry-run works, live blocked until SOLAR_ALLOW_CONTROL=1
        assert adapter.set_backup_reserve(40, dry_run=True).dry_run is True
        assert adapter.set_backup_reserve(40, dry_run=False).success is False

        monkeypatch.setenv("SOLAR_ALLOW_CONTROL", "1")
        adapter.session.request = MagicMock(return_value=_mock_resp({"response": {"code": 201}}))
        live_res = adapter.set_backup_reserve(40.4, dry_run=False)
        assert live_res.success is True and live_res.new_value == 40
        assert adapter.get_system_info().backup_reserve_pct == 40

        live_mode = adapter.set_operation_mode("time_of_use", dry_run=False)
        assert live_mode.success is True
        _, call_kwargs = adapter.session.request.call_args
        assert call_kwargs["json"] == {"default_real_mode": "autonomous"}

    def test_tesla_local_gateway_soe_rescaling(self):
        adapter = TeslaAdapter(
            {
                "gateway_ip": "192.168.1.50",
                "gateway_email": "u@e.com",
                "gateway_password": "pw",
                "verify_ssl": "false",
            }
        )
        adapter.session.post = MagicMock(return_value=_mock_resp({"token": "ok"}))
        adapter.authenticate()
        assert adapter.is_local is True
        assert adapter.get_capabilities().set_backup_reserve is False

        adapter.session.get = MagicMock(
            side_effect=[
                _mock_resp(
                    {
                        "solar": {"instant_power": 0, "energy_exported": 4500000},
                        "load": {"instant_power": 950},
                        "site": {"instant_power": 10},
                        "battery": {"instant_power": 940},
                    }
                ),
                # Raw 52.5% -> rescaled (52.5 - 5) / 0.95 = 50.0%
                _mock_resp({"percentage": 52.5}),
                _mock_resp({"grid_status": "SystemGridConnected"}),
            ]
        )
        flow = adapter.get_power_flow()
        assert flow.soc == 50.0
        assert flow.is_charging is False

        # Local gateway refuses even dry-run control and historical backfill
        assert adapter.set_backup_reserve(30, dry_run=True).success is False
        assert adapter.set_operation_mode("backup_only", dry_run=True).success is False
        with pytest.raises(UnsupportedOperationError):
            adapter.get_historical_day("2026-05-01")


class TestFroniusAdapter:
    def test_fronius_local_solar_api_status_and_multi_device_archive(self):
        adapter = FroniusAdapter({"host": "192.168.1.100"})
        adapter.authenticate()
        assert adapter.is_local is True

        # Non-zero Head.Status.Code must raise SolarAdapterError
        adapter.session.get = MagicMock(
            return_value=_mock_resp({"Head": {"Status": {"Code": 12, "Reason": "No data"}}})
        )
        with pytest.raises(SolarAdapterError):
            adapter.get_power_flow()

        adapter.session.get = MagicMock(
            return_value=_mock_resp(
                {
                    "Head": {"Status": {"Code": 0}},
                    "Body": {
                        "Data": {
                            "Site": {
                                "P_PV": 4600,
                                "P_Load": -1100,
                                "P_Akku": -3000,
                                "P_Grid": -500,
                                "E_Day": 24000,
                                "E_Year": 3400000,
                                "E_Total": 12000000,
                                "rel_SelfConsumption": 89.2,
                            },
                            "Inverters": {"1": {"SOC": 77.0}},
                        }
                    },
                }
            )
        )
        flow = adapter.get_power_flow()
        assert flow.soc == 77.0 and flow.pv_power == 4600.0 and flow.grid_power == -500.0
        assert adapter.get_energy_stats().etoday == 24.0

        # Multiple inverters in archive are summed instead of overwriting
        adapter.session.get = MagicMock(
            return_value=_mock_resp(
                {
                    "Head": {"Status": {"Code": 0}},
                    "Body": {
                        "Data": {
                            "inverter/1": {"Data": {"PowerReal_PAC_Sum": {"Values": {"43200": 2000}}}},
                            "inverter/2": {"Data": {"PowerReal_PAC_Sum": {"Values": {"43200": 1500}}}},
                        }
                    },
                }
            )
        )
        pts = adapter.get_historical_day("2026-05-01")
        assert len(pts) == 1 and pts[0].pv_power == 3500.0

    def test_fronius_cloud_solarweb_official_channels(self):
        with pytest.raises(AuthenticationError):
            FroniusAdapter({}).authenticate()

        adapter = FroniusAdapter(
            {
                "access_key_id": "id",
                "access_key_value": "val",
                "pv_system_id": "sys-uuid",
            }
        )
        adapter.authenticate()
        assert adapter.get_capabilities().historical_backfill is False

        adapter.session.get = MagicMock(
            return_value=_mock_resp(
                {
                    "data": {
                        "channels": [
                            {"channelName": "PowerPV", "value": 3400},
                            {"channelName": "PowerLoad", "value": 1000},
                            {"channelName": "PowerBattCharge", "value": 1800},
                            {"channelName": "PowerFeedIn", "value": 600},
                            {"channelName": "BattSOC", "value": 63},
                        ]
                    }
                }
            )
        )
        flow = adapter.get_power_flow()
        assert flow.soc == 63.0
        assert flow.is_charging is True
        assert flow.battery_power == 1800.0
        # PowerFeedIn +600W export -> canonical -600W
        assert flow.grid_power == -600.0

        adapter.session.get = MagicMock(
            return_value=_mock_resp(
                {"data": [{"channels": [{"channelName": "EnergyProductionTotal", "value": 15000}]}]}
            )
        )
        assert adapter.get_energy_stats().etoday == 15.0

        with pytest.raises(UnsupportedOperationError):
            adapter.get_historical_day("2026-05-01")


class TestDemoAdapter:
    @pytest.mark.parametrize(
        "scenario", ["normal", "cloudy", "low_battery", "outage_risk", "charging"]
    )
    def test_smooth_soc_curve_no_discontinuity(self, scenario: str):
        adapter = DemoSolarAdapter({"scenario": scenario})
        # Verify smooth transition across 17:25 -> 17:35 (no sudden jump!)
        soc_before = adapter.get_power_flow(now=datetime(2026, 6, 15, 17, 25)).soc
        soc_after = adapter.get_power_flow(now=datetime(2026, 6, 15, 17, 35)).soc
        assert abs(soc_after - soc_before) < 2.0

        midday = adapter.get_power_flow(now=datetime(2026, 6, 15, 12, 30))
        night = adapter.get_power_flow(now=datetime(2026, 6, 15, 22, 30))
        assert midday.pv_power > 0 and night.pv_power == 0
        assert adapter.get_energy_stats(now=datetime(2026, 6, 15, 14, 0)).etoday > 0

    def test_demo_off_grid_zero_grid_and_control(self):
        adapter = DemoSolarAdapter({"scenario": "outage_risk"})
        adapter.set_operation_mode("off_grid", dry_run=False)
        night = adapter.get_power_flow(now=datetime(2026, 6, 15, 3, 0))
        assert night.grid_connected is False
        assert night.grid_power == 0.0

        assert adapter.set_backup_reserve(35, dry_run=True).dry_run is True
        live = adapter.set_backup_reserve(35, dry_run=False)
        assert live.success is True and adapter.get_system_info().backup_reserve_pct == 35.0

        pts = adapter.get_historical_day("2026-05-01")
        assert len(pts) == 288
