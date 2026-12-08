"""Weather integration using OpenWeatherMap."""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

logger = logging.getLogger(__name__)

_SECRET_PARAM_RE = re.compile(r"([?&](?:appid|api_key|key|token)=)[^&\s]+", re.IGNORECASE)


def _redact_url_secrets(text: str) -> str:
    return _SECRET_PARAM_RE.sub(r"\1REDACTED", text)


def _weather_config() -> tuple[str, float, float]:
    api_key = os.getenv("OPENWEATHER_API_KEY", "").strip()
    if api_key in ("", "your_openweathermap_api_key", "changeme"):
        api_key = ""
    lat = float(os.getenv("LATITUDE", "0") or "0")
    lon = float(os.getenv("LONGITUDE", "0") or "0")
    return api_key, lat, lon


def get_current_weather() -> dict[str, Any] | None:
    """Fetch current weather from OpenWeatherMap when an API key is configured."""
    api_key, lat, lon = _weather_config()
    if not api_key:
        return None
    try:
        resp = requests.get(
            "https://api.openweathermap.org/data/2.5/weather",
            params={
                "lat": lat,
                "lon": lon,
                "appid": api_key,
                "units": "metric",
            },
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()

        return {
            "temp": data["main"]["temp"],
            "humidity": data["main"]["humidity"],
            "clouds": data["clouds"]["all"],
            "description": data["weather"][0]["description"],
            "wind_speed": data.get("wind", {}).get("speed", 0),
            "sunrise": datetime.fromtimestamp(data["sys"]["sunrise"]).isoformat(),
            "sunset": datetime.fromtimestamp(data["sys"]["sunset"]).isoformat(),
        }
    except Exception as e:
        logger.error("Failed to fetch weather: %s", _redact_url_secrets(str(e)))
        return None


def get_weather_forecast() -> list[dict[str, Any]] | None:
    """Fetch 5-day/3-hour forecast from OpenWeatherMap when an API key is configured."""
    api_key, lat, lon = _weather_config()
    if not api_key:
        return None
    try:
        resp = requests.get(
            "https://api.openweathermap.org/data/2.5/forecast",
            params={
                "lat": lat,
                "lon": lon,
                "appid": api_key,
                "units": "metric",
            },
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()

        forecasts = []
        for item in data["list"]:
            forecasts.append(
                {
                    "timestamp": item["dt_txt"],
                    "dt": item.get("dt"),
                    "temp": item["main"]["temp"],
                    "humidity": item["main"]["humidity"],
                    "clouds": item["clouds"]["all"],
                    "description": item["weather"][0]["description"],
                    "wind_speed": item.get("wind", {}).get("speed", 0),
                }
            )
        return forecasts
    except Exception as e:
        logger.error("Failed to fetch weather forecast: %s", _redact_url_secrets(str(e)))
        return None


def estimate_solar_factor(cloud_cover: float) -> float:
    """Estimate solar production factor based on cloud cover (0.2 to 1.0)."""
    clamped = max(0.0, min(100.0, float(cloud_cover)))
    return max(0.2, 1.0 - (clamped / 100.0) * 0.8)


def get_tomorrow_cloud_forecast() -> float:
    """Get average cloud cover for tomorrow's local daylight hours (6am-6pm)."""
    forecasts = get_weather_forecast()
    if not forecasts:
        return 50.0

    local_tz = datetime.now().astimezone().tzinfo
    tomorrow = (datetime.now() + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    tomorrow_end = tomorrow + timedelta(days=1)

    daylight_clouds: list[float] = []
    for f in forecasts:
        if f.get("dt") is not None:
            ts_local = datetime.fromtimestamp(float(f["dt"]), tz=timezone.utc).astimezone(
                local_tz
            ).replace(tzinfo=None)
        else:
            # OpenWeatherMap dt_txt is UTC
            ts_utc = datetime.strptime(f["timestamp"], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone.utc
            )
            ts_local = ts_utc.astimezone(local_tz).replace(tzinfo=None)

        if tomorrow <= ts_local < tomorrow_end and 6 <= ts_local.hour <= 18:
            daylight_clouds.append(float(f["clouds"]))

    if daylight_clouds:
        return sum(daylight_clouds) / len(daylight_clouds)
    return 50.0
