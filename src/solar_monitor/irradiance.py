"""Zero-API-key solar irradiance & hourly PV yield forecasting via Open-Meteo.

Inspired by pvlib-python and Predbat: fetches hourly Global Horizontal
Irradiance (GHI, W/m²), cloud cover, and ambient temperature from Open-Meteo's
free public forecast API (no API key needed) and applies thermal + inverter
efficiency derating to predict hourly PV output (W) and daily kWh yield.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

import requests

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
DEFAULT_ARRAY_PEAK_W = 6500.0
DEFAULT_SYSTEM_EFFICIENCY = 0.84  # Inverter + wiring + soiling loss factor
TEMP_COEFF_PER_C = -0.004  # Typical crystalline silicon (-0.4% / °C above 25°C)


@dataclass
class HourlyIrradiancePoint:
    timestamp: str
    hour: int
    ghi_w_m2: float
    cloud_cover_pct: float
    temp_c: float
    predicted_pv_w: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IrradianceForecast:
    source: str  # "open-meteo" or "clear-sky-fallback"
    latitude: float
    longitude: float
    array_peak_w: float
    today_remaining_kwh: float
    tomorrow_total_kwh: float
    peak_pv_w: float
    peak_hour: str | None
    hourly: list[HourlyIrradiancePoint]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "array_peak_w": self.array_peak_w,
            "today_remaining_kwh": round(self.today_remaining_kwh, 2),
            "tomorrow_total_kwh": round(self.tomorrow_total_kwh, 2),
            "peak_pv_w": round(self.peak_pv_w, 1),
            "peak_hour": self.peak_hour,
            "hourly": [p.to_dict() for p in self.hourly],
        }


def ghi_to_pv_watts(
    ghi_w_m2: float,
    array_peak_w: float = DEFAULT_ARRAY_PEAK_W,
    temp_c: float = 25.0,
    system_efficiency: float = DEFAULT_SYSTEM_EFFICIENCY,
) -> float:
    """Convert GHI (W/m²) to expected AC PV power (W) with cell temperature derating."""
    if ghi_w_m2 <= 0 or array_peak_w <= 0:
        return 0.0
    # Standard Test Conditions (STC) = 1000 W/m², 25°C cell temp; NOCT rise ~ 0.03 * GHI
    cell_temp = temp_c + 0.03 * ghi_w_m2
    temp_factor = max(0.7, min(1.12, 1.0 + TEMP_COEFF_PER_C * (cell_temp - 25.0)))
    raw_w = array_peak_w * (ghi_w_m2 / 1000.0) * system_efficiency * temp_factor
    return round(min(array_peak_w, max(0.0, raw_w)), 1)


def _fallback_hourly(
    array_peak_w: float,
    hours: int = 36,
    now: datetime | None = None,
    cloud_cover_pct: float = 35.0,
) -> list[HourlyIrradiancePoint]:
    """Deterministic sinusoidal solar irradiance fallback when offline or lat/lon unset."""
    dt0 = (now or datetime.now()).replace(minute=0, second=0, microsecond=0)
    cloud_mult = max(0.25, 1.0 - (cloud_cover_pct / 100.0) * 0.72)
    points: list[HourlyIrradiancePoint] = []
    for offset in range(hours):
        dt = dt0 + timedelta(hours=offset)
        h = dt.hour
        if 6 <= h <= 18:
            ghi = round(920.0 * (math.sin(math.pi * (h - 6) / 12.0) ** 1.25) * cloud_mult, 1)
        else:
            ghi = 0.0
        pv_w = ghi_to_pv_watts(ghi, array_peak_w=array_peak_w, temp_c=24.0)
        points.append(
            HourlyIrradiancePoint(
                timestamp=dt.isoformat(timespec="seconds"),
                hour=h,
                ghi_w_m2=ghi,
                cloud_cover_pct=cloud_cover_pct,
                temp_c=24.0,
                predicted_pv_w=pv_w,
            )
        )
    return points


def get_irradiance_forecast(
    latitude: float | None = None,
    longitude: float | None = None,
    array_peak_w: float | None = None,
    hours: int = 36,
    now: datetime | None = None,
) -> IrradianceForecast:
    """Fetch hourly solar irradiance and predicted PV watts (zero API key required)."""
    lat = (
        float(latitude)
        if latitude is not None
        else float(os.getenv("LATITUDE", "0") or "0")
    )
    lon = (
        float(longitude)
        if longitude is not None
        else float(os.getenv("LONGITUDE", "0") or "0")
    )
    peak_w = (
        float(array_peak_w)
        if array_peak_w is not None
        else float(os.getenv("SOLAR_ARRAY_PEAK_W", str(DEFAULT_ARRAY_PEAK_W)))
    )
    clamped_hours = max(6, min(int(hours), 72))
    dt_now = now or datetime.now()

    source = "clear-sky-fallback"
    hourly: list[HourlyIrradiancePoint] = []

    if lat != 0.0 or lon != 0.0:
        try:
            resp = requests.get(
                OPEN_METEO_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "hourly": "shortwave_radiation,cloud_cover,temperature_2m",
                    "forecast_days": 3,
                    "timezone": "auto",
                },
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            hdata = data.get("hourly") or {}
            times = hdata.get("time") or []
            ghis = hdata.get("shortwave_radiation") or []
            clouds = hdata.get("cloud_cover") or []
            temps = hdata.get("temperature_2m") or []

            start_floor = dt_now.replace(minute=0, second=0, microsecond=0)
            for t_str, ghi_v, cld_v, tmp_v in zip(times, ghis, clouds, temps):
                try:
                    ts = datetime.fromisoformat(t_str)
                except ValueError:
                    continue
                if ts < start_floor:
                    continue
                ghi = max(0.0, float(ghi_v or 0.0))
                cld = max(0.0, min(100.0, float(cld_v or 0.0)))
                tmp = float(tmp_v if tmp_v is not None else 25.0)
                pv_w = ghi_to_pv_watts(ghi, array_peak_w=peak_w, temp_c=tmp)
                hourly.append(
                    HourlyIrradiancePoint(
                        timestamp=ts.isoformat(timespec="seconds"),
                        hour=ts.hour,
                        ghi_w_m2=round(ghi, 1),
                        cloud_cover_pct=round(cld, 1),
                        temp_c=round(tmp, 1),
                        predicted_pv_w=pv_w,
                    )
                )
                if len(hourly) >= clamped_hours:
                    break
            if hourly:
                source = "open-meteo"
        except Exception as exc:
            logger.warning("Open-Meteo irradiance fetch failed, using fallback: %s", exc)

    if not hourly:
        hourly = _fallback_hourly(peak_w, hours=clamped_hours, now=dt_now)

    today_str = dt_now.strftime("%Y-%m-%d")
    tomorrow_str = (dt_now + timedelta(days=1)).strftime("%Y-%m-%d")

    today_wh = sum(p.predicted_pv_w for p in hourly if p.timestamp.startswith(today_str))
    tomorrow_wh = sum(p.predicted_pv_w for p in hourly if p.timestamp.startswith(tomorrow_str))

    peak_point = max(hourly, key=lambda p: p.predicted_pv_w) if hourly else None
    return IrradianceForecast(
        source=source,
        latitude=lat,
        longitude=lon,
        array_peak_w=peak_w,
        today_remaining_kwh=today_wh / 1000.0,
        tomorrow_total_kwh=tomorrow_wh / 1000.0,
        peak_pv_w=peak_point.predicted_pv_w if peak_point else 0.0,
        peak_hour=peak_point.timestamp if peak_point else None,
        hourly=hourly,
    )
