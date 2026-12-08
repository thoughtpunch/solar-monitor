#!/usr/bin/env python3
"""Universal home solar & battery monitor — works with any registered solar adapter."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from solar_monitor import __version__, get_data_dir, load_env
from solar_monitor.adapters import BaseSolarAdapter, get_adapter
from solar_monitor.alerts import (
    check_and_alert,
    check_overnight_alert,
    check_situational_alerts,
)
from solar_monitor.database import (
    get_average_nighttime_load,
    init_db,
    store_forecast,
    store_reading,
    store_weather,
)
from solar_monitor.forecast import (
    BATTERY_CAPACITY_WH,
    BATTERY_SAFETY_CUTOFF,
    OvernightForecast,
    forecast_battery,
    forecast_overnight,
    get_sunrise_sunset,
    set_sun_times,
)
from solar_monitor.models import EnergyStats
from solar_monitor.weather import get_current_weather, get_tomorrow_cloud_forecast

logger = logging.getLogger(__name__)

CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "300"))
WEATHER_INTERVAL = 1800

_last_weather_check: float = 0.0
_last_weather: dict[str, Any] | None = None
_last_overnight_forecast_date: str | None = None
_last_tomorrow_clouds_date: str | None = None
_last_tomorrow_clouds: float = 50.0


def _resolve_widget_data_path(output_path: str | None = None) -> Path:
    if output_path:
        return Path(output_path)
    explicit = os.getenv("SOLAR_WIDGET_DATA_PATH", "").strip()
    if explicit:
        return Path(explicit)
    return get_data_dir() / "widget_data.json"


def fetch_weather(force: bool = False) -> dict[str, Any] | None:
    """Fetch and store weather, throttled to WEATHER_INTERVAL."""
    global _last_weather_check, _last_weather
    now = time.time()
    if not force and now - _last_weather_check < WEATHER_INTERVAL and _last_weather:
        return _last_weather

    weather = get_current_weather()
    if weather:
        store_weather(**weather)
        if weather.get("sunrise") and weather.get("sunset"):
            set_sun_times(weather["sunrise"], weather["sunset"])
        _last_weather = weather
        _last_weather_check = now
        logger.info(
            "Weather: %s, %s°C, clouds %s%%",
            weather["description"],
            weather["temp"],
            weather["clouds"],
        )
    return weather


def write_widget_data(
    soc: float,
    pv_power: float,
    load_power: float,
    battery_power: float,
    is_charging: bool,
    forecast: Any,
    weather: dict[str, Any] | None,
    overnight: OvernightForecast | None = None,
    *,
    adapter_name: str = "solark",
    site_id: str = "",
    grid_power: float = 0.0,
    etoday: float = 0.0,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
    output_path: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically write current state JSON for the macOS widget and web dashboard."""
    dt = now or datetime.now()
    sunrise_today, sunset_today = get_sunrise_sunset(dt)
    sunrise_tomorrow, _ = get_sunrise_sunset(dt + timedelta(days=1))

    is_nighttime = dt >= sunset_today or dt < sunrise_today

    if dt < sunrise_today:
        next_sun_event = "sunrise"
        next_sun_time = sunrise_today
    elif dt < sunset_today:
        next_sun_event = "sunset"
        next_sun_time = sunset_today
    else:
        next_sun_event = "sunrise"
        next_sun_time = sunrise_tomorrow

    hours_until_sun = max(0.0, (next_sun_time - dt).total_seconds() / 3600)

    hours_until_empty = min(forecast.hours_until_empty, 999)
    empty_at = (
        (dt + timedelta(hours=hours_until_empty)).strftime("%H:%M")
        if hours_until_empty < 999
        else None
    )

    data: dict[str, Any] = {
        "updated": dt.isoformat(timespec="seconds"),
        "adapter": adapter_name,
        "site_id": site_id,
        "simulated": adapter_name == "demo",
        "soc": soc,
        "pv_power": pv_power,
        "load_power": load_power,
        "battery_power": battery_power,
        "grid_power": grid_power,
        "etoday": etoday,
        "is_charging": is_charging,
        "is_nighttime": is_nighttime,
        "sun": {
            "event": next_sun_event,
            "hours": round(hours_until_sun, 1),
            "time": next_sun_time.strftime("%H:%M"),
            "sunrise": sunrise_today.strftime("%H:%M"),
            "sunset": sunset_today.strftime("%H:%M"),
        },
        "forecast": {
            "soc_at_sunrise": forecast.estimated_soc_at_sunrise,
            "soc_at_usable": forecast.estimated_soc_at_usable,
            "hours_until_sunrise": forecast.hours_until_sunrise,
            "hours_until_usable_solar": forecast.hours_until_usable_solar,
            "hours_until_empty": hours_until_empty,
            "will_deplete": forecast.will_deplete,
            "drain_rate_w": forecast.drain_rate_w,
            "drain_pct_per_hour": round(
                (forecast.drain_rate_w / battery_capacity_wh) * 100, 1
            )
            if forecast.drain_rate_w > 0 and battery_capacity_wh > 0
            else 0.0,
            "risk_level": forecast.risk_level,
            "empty_at": empty_at,
        },
        "weather": weather,
    }
    if overnight:
        data["overnight"] = asdict(overnight)

    target_path = _resolve_widget_data_path(output_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    # Atomic write via temp file in same directory so concurrent readers never see partial JSON
    fd, tmp_name = tempfile.mkstemp(dir=target_path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2, default=str)
        os.replace(tmp_name, target_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return data


def run_overnight_forecast(
    soc: float,
    weather: dict[str, Any] | None = None,
    *,
    force: bool = False,
    now: datetime | None = None,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
    safety_cutoff: float = BATTERY_SAFETY_CUTOFF,
    adapter_name: str | None = None,
) -> OvernightForecast | None:
    """Run the evening/overnight forecast using tomorrow's cached weather."""
    global _last_overnight_forecast_date, _last_tomorrow_clouds_date, _last_tomorrow_clouds

    dt = now or datetime.now()
    today = dt.strftime("%Y-%m-%d")

    if not force and 8 <= dt.hour < 16:
        return None

    if _last_tomorrow_clouds_date != today:
        _last_tomorrow_clouds = get_tomorrow_cloud_forecast()
        _last_tomorrow_clouds_date = today
    tomorrow_clouds = _last_tomorrow_clouds

    avg_night_load = get_average_nighttime_load(adapter=adapter_name)
    if avg_night_load <= 0:
        avg_night_load = 500.0

    overnight = forecast_overnight(
        current_soc=soc,
        avg_overnight_load_w=avg_night_load,
        tomorrow_cloud_pct=tomorrow_clouds,
        now=dt,
        battery_capacity_wh=battery_capacity_wh,
        safety_cutoff=safety_cutoff,
    )

    if _last_overnight_forecast_date != today:
        logger.info(
            "Overnight forecast: SOC=%.0f%% | Load=%.0fW | Clouds=%.0f%% | "
            "SOC@usable=%.0f%% | Risk=%s",
            soc,
            avg_night_load,
            tomorrow_clouds,
            overnight.estimated_soc_at_10am,
            overnight.risk_level.upper(),
        )
        _last_overnight_forecast_date = today

    return overnight


def check_battery(
    adapter: BaseSolarAdapter,
    *,
    send_alerts: bool = True,
    write_widget: bool = True,
) -> dict[str, Any] | None:
    """Poll adapter, store reading, run forecasts, update widget JSON, and alert."""
    try:
        flow = adapter.get_power_flow()
    except Exception as e:
        logger.error("Error reading power flow (%s): %s", adapter.name, e)
        return None

    # Decouple cumulative energy stats so a secondary failure never discards live flow
    try:
        stats = adapter.get_energy_stats()
    except Exception as e:
        logger.warning("Energy stats unavailable (%s): %s", adapter.name, e)
        stats = EnergyStats()

    store_reading(
        soc=flow.soc,
        pv_power=flow.pv_power,
        load_power=flow.load_power,
        battery_power=flow.battery_power,
        grid_power=flow.grid_power,
        is_charging=flow.is_charging,
        etoday=stats.etoday,
        emonth=stats.emonth,
        eyear=stats.eyear,
        etotal=stats.etotal,
        adapter=adapter.name,
        timestamp=flow.timestamp,
        site_id=flow.site_id,
    )

    logger.info(
        "[%s] SOC: %.1f%% | PV: %.0fW | Load: %.0fW | Batt: %.0fW (%s) | Today: %.2fkWh",
        adapter.name,
        flow.soc,
        flow.pv_power,
        flow.load_power,
        flow.battery_power,
        "↑chrg" if flow.is_charging else "↓drain",
        stats.etoday,
    )

    weather = fetch_weather()
    cloud_cover = float(weather["clouds"]) if weather else 50.0

    fc = forecast_battery(
        soc=flow.soc,
        load_power_w=flow.load_power,
        pv_power_w=flow.pv_power,
        battery_power_w=flow.battery_power,
        is_charging=flow.is_charging,
        now=datetime.now(),
        battery_capacity_wh=adapter.battery_capacity_wh,
        cloud_cover=cloud_cover,
        safety_cutoff=adapter.safety_cutoff_pct,
    )
    store_forecast(fc, cloud_cover=cloud_cover)

    overnight = run_overnight_forecast(
        flow.soc,
        weather,
        battery_capacity_wh=adapter.battery_capacity_wh,
        safety_cutoff=adapter.safety_cutoff_pct,
        adapter_name=adapter.name,
    )

    snapshot: dict[str, Any] = {
        "simulated": adapter.name == "demo",
        "flow": flow.to_dict(),
        "energy": stats.to_dict(),
        "forecast": fc.to_dict(),
        "overnight": overnight.to_dict() if overnight else None,
        "weather": weather,
    }

    if write_widget:
        try:
            write_widget_data(
                flow.soc,
                flow.pv_power,
                flow.load_power,
                flow.battery_power,
                flow.is_charging,
                fc,
                weather,
                overnight,
                adapter_name=adapter.name,
                site_id=flow.site_id,
                grid_power=flow.grid_power,
                etoday=stats.etoday,
                battery_capacity_wh=adapter.battery_capacity_wh,
            )
        except Exception as e:
            logger.error("Failed to write widget snapshot: %s", e)

    if send_alerts:
        whatsapp = os.getenv("WHATSAPP_PHONE")
        check_and_alert(fc, whatsapp_phone=whatsapp)
        if overnight:
            check_overnight_alert(overnight, whatsapp_phone=whatsapp)
        check_situational_alerts(
            soc=flow.soc,
            load_power_w=flow.load_power,
            pv_power_w=flow.pv_power,
            is_charging=flow.is_charging,
            whatsapp_phone=whatsapp,
            battery_capacity_wh=adapter.battery_capacity_wh,
            safety_cutoff=adapter.safety_cutoff_pct,
            grid_connected=flow.grid_connected,
            grid_power_w=flow.grid_power,
        )

    return snapshot


def main(adapter_name: str | None = None, once: bool = False) -> int:
    load_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    init_db()
    adapter = get_adapter(adapter_name)
    if adapter.name == "demo":
        logger.warning(
            "Running with simulated Demo adapter (no hardware credentials configured)."
        )
    adapter.authenticate()
    info = adapter.get_system_info()
    interval = int(os.getenv("CHECK_INTERVAL", str(CHECK_INTERVAL)))

    logger.info(
        "Solar Monitor v%s — Adapter: %s (%s) | Site: %s",
        __version__,
        adapter.display_name,
        info.connection_mode,
        info.site_id,
    )
    logger.info("Check interval: %ss", interval)

    if once:
        return 0 if check_battery(adapter) is not None else 1

    while True:
        check_battery(adapter)
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())
