"""Regression & unit tests for database, forecast, weather, alerts, monitor, backfill, and analyze."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from solar_monitor import alerts, analyze, backfill, database, forecast, monitor, weather
from solar_monitor.adapters import DemoSolarAdapter
from solar_monitor.models import HistoricalPoint


def test_database_timestamp_window_accuracy_and_legacy_migration(tmp_path: Path, monkeypatch):
    """Regression: ISO 'T' timestamps must be accurately filtered by time window."""
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        """CREATE TABLE readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            soc REAL, pv_power REAL, load_power REAL,
            battery_power REAL, grid_power REAL, is_charging INTEGER,
            etoday REAL, emonth REAL, eyear REAL, etotal REAL
        )"""
    )
    conn.execute(
        "INSERT INTO readings (timestamp, soc, pv_power, load_power, battery_power, grid_power, is_charging) "
        "VALUES ('2025-01-01T12:00:00', 80, 2000, 500, 1500, 0, 1)"
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("SOLAR_DB_PATH", str(legacy_db))
    database.init_db()

    now = datetime.now()
    # One reading 10 minutes ago (inside 1-hour window) and one 3 hours ago (outside 1-hour window)
    ts_recent = (now - timedelta(minutes=10)).isoformat(timespec="seconds")
    ts_old = (now - timedelta(hours=3)).isoformat(timespec="seconds")
    database.store_reading(75, 2200, 650, 1550, 0, True, etoday=12.4, adapter="solark", timestamp=ts_recent)
    database.store_reading(68, 0, 520, 520, 0, False, adapter="solark", timestamp=ts_old)

    last_1h = database.get_recent_readings(hours=1)
    assert len(last_1h) == 1
    assert last_1h[0]["timestamp"] == ts_recent

    last_6h = database.get_recent_readings(hours=6)
    assert len(last_6h) == 2

    database.store_weather(27.0, 80, 40, "scattered clouds", 3.2, "2026-05-01T05:30:00", "2026-05-01T17:45:00")
    fc = forecast.forecast_battery(70, 500, 0, 500, False, now=datetime(2026, 5, 1, 21, 0))
    database.store_forecast(fc, cloud_cover=40)
    database.store_alert("Test alert", alert_type="realtime")

    assert database.get_average_load(6) > 0
    assert len(database.get_average_usage_by_hour(7)) >= 1
    assert database.get_peak_usage(7)["peak_load_w"] >= 520
    assert database.get_daily_summary(ts_recent[:10])["readings_count"] >= 1
    assert len(database.get_daily_summaries(7)) >= 1
    assert len(database.get_weather_history(7)) == 1
    assert len(database.get_recent_alerts(10)) == 1
    assert database.get_hours_left_at_current_usage(70, 500, 15000, 20) == 15.0
    assert database.get_hours_left_at_current_usage(70, 0) == float("inf")

    stats = database.get_db_stats()
    assert stats["readings_count"] == 3
    assert "db_path" not in stats  # Host filesystem path not leaked


def test_forecast_post_midnight_morning_and_high_cutoff():
    """Regressions for 02:00 overnight, 07:00 pre-usable morning, and high safety cutoff."""
    forecast.set_sun_times("2026-05-01T06:00:00", "2026-05-01T18:00:00")
    forecast.set_sun_times("2026-05-02T06:00:00", "2026-05-02T18:00:00")

    # 1. At 07:00 with 50% clouds (usable solar at 09:00), hours_until_usable must be 2.0h (not 26h!)
    morning_fc = forecast.forecast_battery(
        soc=40,
        load_power_w=500,
        pv_power_w=100,
        battery_power_w=400,
        is_charging=False,
        now=datetime(2026, 5, 1, 7, 0),
        cloud_cover=50.0,
    )
    assert morning_fc.hours_until_usable_solar == pytest.approx(2.0, abs=0.05)

    # 2. At 02:00, forecast_overnight models remaining current night (02:00 -> 09:00 = 7h, not 15h!)
    post_midnight = forecast.forecast_overnight(
        current_soc=50,
        avg_overnight_load_w=400,
        tomorrow_cloud_pct=50.0,
        now=datetime(2026, 5, 1, 2, 0),
    )
    assert post_midnight.hours_on_battery == pytest.approx(7.0, abs=0.05)

    # 3. High safety_cutoff (75%) with 70% SOC must be critical and will_survive=False
    high_cutoff = forecast.forecast_overnight(
        current_soc=70,
        avg_overnight_load_w=0,
        tomorrow_cloud_pct=50.0,
        now=datetime(2026, 5, 1, 18, 0),
        safety_cutoff=75.0,
    )
    assert high_cutoff.will_survive is False
    assert high_cutoff.risk_level == "critical"

    # 4. What-if scenario with load_delta_w=-200 and extra_capacity_wh=0 only changes load
    sim = forecast.simulate_scenario(
        current_soc=48,
        avg_overnight_load_w=700,
        tomorrow_cloud_pct=90,
        extra_capacity_wh=0.0,
        load_delta_w=-200,
        now=datetime(2026, 5, 1, 18, 0),
    )
    assert sim.extra_capacity_wh == 0.0
    assert sim.surplus_gain_wh > 0
    assert sim.soc_gain_at_usable_pct > 0


def test_weather_short_circuit_and_secret_redaction(monkeypatch):
    # Without OPENWEATHER_API_KEY, zero outbound HTTP requests occur
    with patch("solar_monitor.weather.requests.get") as mock_get:
        assert weather.get_current_weather() is None
        assert weather.get_tomorrow_cloud_forecast() == 50.0
        mock_get.assert_not_called()

    monkeypatch.setenv("OPENWEATHER_API_KEY", "SECRET_OWM_KEY")
    tomorrow = (datetime.now() + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    current_resp = MagicMock()
    current_resp.json.return_value = {
        "main": {"temp": 28.5, "humidity": 76},
        "clouds": {"all": 45},
        "weather": [{"description": "broken clouds"}],
        "wind": {"speed": 2.1},
        "sys": {"sunrise": 1777634000, "sunset": 1777678000},
    }
    fc_resp = MagicMock()
    fc_resp.json.return_value = {
        "list": [
            {
                "dt": tomorrow.timestamp(),
                "dt_txt": tomorrow.strftime("%Y-%m-%d %H:%M:%S"),
                "main": {"temp": 26, "humidity": 80},
                "clouds": {"all": 80},
                "weather": [{"description": "rain"}],
                "wind": {"speed": 3.0},
            },
        ]
    }
    with patch("solar_monitor.weather.requests.get", side_effect=[current_resp, fc_resp]):
        cur = weather.get_current_weather()
        assert cur is not None and cur["clouds"] == 45
        assert weather.get_tomorrow_cloud_forecast() == 80.0

    # Secret redaction helper
    assert "SECRET_OWM_KEY" not in weather._redact_url_secrets(
        "401 for https://api.openweathermap.org?appid=SECRET_OWM_KEY&lat=1"
    )


def test_alerts_ntfy_int_priority_escalation_and_grid_suppression(monkeypatch):
    # Grid-tied battery resting at reserve while grid supplies house must NOT fire critical_soc
    grid_alerts = alerts.evaluate_situational_alerts(
        soc=20,
        load_power_w=800,
        pv_power_w=0,
        is_charging=False,
        now=datetime(2026, 5, 1, 22, 0),
        grid_connected=True,
        grid_power_w=800.0,
    )
    assert not any(a["alert_type"] == "critical_soc" for a in grid_alerts)

    # Off-grid at 22:00 with 22% SOC DOES fire critical_soc and low_soc_10pm
    offgrid_alerts = alerts.evaluate_situational_alerts(
        soc=22,
        load_power_w=600,
        pv_power_w=0,
        is_charging=False,
        now=datetime(2026, 5, 1, 22, 0),
        grid_connected=False,
    )
    assert {"low_soc_10pm", "critical_soc"}.issubset({a["alert_type"] for a in offgrid_alerts})

    # Verify ntfy receives integer priority AND warning -> critical escalation is NOT blocked
    monkeypatch.setenv("NTFY_TOPIC", "solar-test")
    captured_payloads = []

    def fake_urlopen(req, timeout=10):
        captured_payloads.append(json.loads(req.data.decode()))
        return MagicMock()

    with patch("solar_monitor.alerts.urllib.request.urlopen", side_effect=fake_urlopen):
        warn_fc = forecast.BatteryForecast(35, 500, 5.0, 6.0, 8.0, False, 25, 25, "warning")
        crit_fc = forecast.BatteryForecast(22, 500, 1.0, 6.0, 8.0, True, 10, 10, "critical")
        alerts.check_and_alert(warn_fc)
        alerts.check_and_alert(crit_fc)

    assert len(captured_payloads) == 2
    assert captured_payloads[0]["priority"] == 4
    assert captured_payloads[1]["priority"] == 5

    # Exercise overnight alert, situational alert dispatch, iMessage, and WhatsApp channels
    monkeypatch.setenv("IMESSAGE_TO", "user@example.com")
    with patch("solar_monitor.alerts.urllib.request.urlopen", side_effect=fake_urlopen):
        ov_crit = forecast.forecast_overnight(25, 900, 90, now=datetime(2026, 5, 1, 18, 0))
        alerts.check_overnight_alert(ov_crit, whatsapp_phone="+15551234567")
        fired = alerts.check_situational_alerts(
            soc=22,
            load_power_w=2000,
            pv_power_w=0,
            is_charging=False,
            whatsapp_phone="+15551234567",
            now=datetime(2026, 5, 1, 18, 30),
        )
        assert len(fired) >= 2


def test_backfill_dedup_15min_cadence_and_outage_postmortem(capsys):
    """Regressions: exact dedup row counts, 15-min kWh math, and accurate evening outage lookup."""
    # 1. Cadence-agnostic kWh integration: four 15-min 1000W points = 1.0 kWh (not 0.333 kWh!)
    pts_15m = [
        HistoricalPoint(f"2026-04-10T12:{m:02d}:00", 80.0, 1000.0, 500.0, 500.0, 0.0, True)
        for m in (0, 15, 30, 45)
    ]
    backfill._ensure_dedup_index()
    inserted_first = backfill.store_historical_points(pts_15m, adapter_name="solaredge")
    inserted_dup = backfill.store_historical_points(pts_15m, adapter_name="solaredge")
    assert inserted_first == 4
    assert inserted_dup == 0

    backfill.compute_daily_summaries()
    summary = database.get_daily_summary("2026-04-10")
    assert summary["total_generation"] == pytest.approx(1.0, abs=0.05)

    # 2. Controlled outage scenario: 6pm=70%, 10pm=53%, 2am=18% (cutoff), 9am=35% (recovered)
    for ts, soc, load in [
        ("2026-04-15T18:00:00", 70.0, 600.0),
        ("2026-04-15T22:00:00", 53.0, 500.0),
        ("2026-04-16T02:00:00", 18.0, 450.0),
        ("2026-04-16T09:00:00", 35.0, 400.0),
        # Safe night
        ("2026-04-16T18:00:00", 90.0, 500.0),
        ("2026-04-17T06:00:00", 55.0, 400.0),
    ]:
        database.store_reading(soc, 0.0, load, load, 0.0, False, adapter="solark", timestamp=ts)

    report = analyze.get_analysis_report(safety_cutoff=20.0, adapter="solark")
    assert report["summary"]["outages_count"] == 1
    assert report["summary"]["outage_nights_count"] == 1
    assert report["summary"]["safe_nights_count"] == 1
    assert report["summary"]["recommended_6pm_alert_threshold_pct"] == 80.0
    assert report["outages"][0]["soc_at_6pm"] == 70.0
    assert report["outages"][0]["soc_at_10pm"] == 53.0
    assert report["outages"][0]["recovery_time"] == "09:00"

    analyze.print_report(safety_cutoff=20.0, adapter="solark")
    out = capsys.readouterr().out
    assert "OUTAGES FOUND: 1" in out
    assert "Recommended 6pm alert threshold: 80%" in out


def test_monitor_check_battery_and_sun_event_before_sunrise():
    demo = DemoSolarAdapter({"scenario": "normal"})
    snap = monitor.check_battery(demo, send_alerts=False, write_widget=True)
    assert snap is not None and snap["simulated"] is True

    # Before sunrise (03:00), next sun event must be "sunrise", not "sunset"
    fc = forecast.forecast_battery(60, 400, 0, 400, False, now=datetime(2026, 5, 1, 3, 0))
    w = monitor.write_widget_data(
        60, 0, 400, 400, False, fc, None, now=datetime(2026, 5, 1, 3, 0)
    )
    assert w["sun"]["event"] == "sunrise"
    assert w["is_nighttime"] is True
