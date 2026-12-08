"""Battery depletion forecasting and what-if simulation engine."""

from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class BatteryForecast:
    current_soc: float
    drain_rate_w: float
    hours_until_empty: float
    hours_until_sunrise: float
    hours_until_usable_solar: float
    will_deplete: bool
    estimated_soc_at_sunrise: float
    estimated_soc_at_usable: float
    risk_level: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if d["hours_until_empty"] == float("inf"):
            d["hours_until_empty"] = None
        return d


@dataclass
class OvernightForecast:
    """Evening/night prediction for the battery period through morning usable solar."""

    generated_at: str
    soc_at_sunset: float
    avg_overnight_load_w: float
    tomorrow_cloud_pct: float
    tomorrow_usable_solar_hour: float
    hours_on_battery: float
    energy_needed_wh: float
    energy_available_wh: float
    surplus_deficit_wh: float
    estimated_soc_at_10am: float
    estimated_empty_time: str
    will_survive: bool
    risk_level: str
    action_needed: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScenarioSimulation:
    """What-if comparison between baseline and modified solar/battery scenario."""

    baseline: OvernightForecast
    simulated: OvernightForecast
    extra_capacity_wh: float
    load_delta_w: float
    cloud_cover_pct: float
    soc_gain_at_usable_pct: float
    surplus_gain_wh: float
    outage_prevented: bool
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline.to_dict(),
            "simulated": self.simulated.to_dict(),
            "parameters": {
                "extra_capacity_wh": self.extra_capacity_wh,
                "load_delta_w": self.load_delta_w,
                "cloud_cover_pct": self.cloud_cover_pct,
            },
            "impact": {
                "soc_gain_at_usable_pct": round(self.soc_gain_at_usable_pct, 1),
                "surplus_gain_wh": round(self.surplus_gain_wh, 1),
                "outage_prevented": self.outage_prevented,
                "summary": self.summary,
            },
        }


BATTERY_SAFETY_CUTOFF = float(os.environ.get("BATTERY_SAFETY_CUTOFF", "20"))
BATTERY_CAPACITY_WH = float(os.environ.get("BATTERY_CAPACITY_WH", "15000"))

CLOUDY_USABLE_SOLAR_HOUR = 10.0
CLEAR_USABLE_SOLAR_HOUR = 8.0

_sun_cache: dict[str, datetime] = {}


def _classify_risk(
    projected_soc: float,
    safety_cutoff: float,
    *,
    watch_margin: float = 15.0,
    ok_margin: float = 30.0,
) -> str:
    """Classify risk relative to the configured safety_cutoff (never below it)."""
    if projected_soc < safety_cutoff:
        return "critical"
    warning_ceil = max(safety_cutoff + watch_margin, 35.0)
    ok_floor = max(safety_cutoff + ok_margin, 50.0)
    if projected_soc >= ok_floor:
        return "ok"
    if projected_soc >= warning_ceil:
        return "watch"
    return "warning"


def get_sunrise_sunset(date: datetime) -> tuple[datetime, datetime]:
    """Get sunrise/sunset from cache or OpenWeatherMap (when configured), else 06:00/18:00."""
    date_key = date.strftime("%Y-%m-%d")

    if f"{date_key}_sunrise" in _sun_cache:
        return _sun_cache[f"{date_key}_sunrise"], _sun_cache[f"{date_key}_sunset"]

    try:
        from solar_monitor.weather import get_current_weather

        weather = get_current_weather()
        if weather and weather.get("sunrise") and weather.get("sunset"):
            sunrise = datetime.fromisoformat(weather["sunrise"])
            sunset = datetime.fromisoformat(weather["sunset"])
            target_date = date.date() if isinstance(date, datetime) else date
            if sunrise.date() != target_date:
                sunrise = sunrise.replace(
                    year=target_date.year, month=target_date.month, day=target_date.day
                )
            if sunset.date() != target_date:
                sunset = sunset.replace(
                    year=target_date.year, month=target_date.month, day=target_date.day
                )
            _sun_cache[f"{date_key}_sunrise"] = sunrise
            _sun_cache[f"{date_key}_sunset"] = sunset
            return sunrise, sunset
    except Exception:
        pass

    sunrise = date.replace(hour=6, minute=0, second=0, microsecond=0)
    sunset = date.replace(hour=18, minute=0, second=0, microsecond=0)
    return sunrise, sunset


def set_sun_times(sunrise_iso: str, sunset_iso: str) -> None:
    """Cache sunrise/sunset from external source."""
    sunrise = datetime.fromisoformat(sunrise_iso)
    sunset = datetime.fromisoformat(sunset_iso)
    date_key = sunrise.strftime("%Y-%m-%d")
    _sun_cache[f"{date_key}_sunrise"] = sunrise
    _sun_cache[f"{date_key}_sunset"] = sunset


def estimate_usable_solar_hour(cloud_cover: float = 50.0) -> float:
    """When solar becomes usable: 08:00 clear, 10:00 overcast, linearly interpolated."""
    t = max(0.0, min(float(cloud_cover), 100.0)) / 100.0
    return CLEAR_USABLE_SOLAR_HOUR + t * (
        CLOUDY_USABLE_SOLAR_HOUR - CLEAR_USABLE_SOLAR_HOUR
    )


def _load_hourly_profile(adapter: str | None = None) -> dict[int, float]:
    """Load historical overnight hourly load profile from SQLite, with residential fallback."""
    try:
        from solar_monitor.database import get_hourly_load_profile

        profile = get_hourly_load_profile(days=30, adapter=adapter)
        if profile and len(profile) >= 8:
            return profile
    except Exception:
        pass

    # Generic residential overnight load curve (W) when <8 hours of history exist
    return {
        17: 700, 18: 740, 19: 687, 20: 622, 21: 550, 22: 475,
        23: 428, 0: 397, 1: 373, 2: 359, 3: 349, 4: 342,
        5: 333, 6: 355, 7: 411, 8: 500, 9: 550,
    }


def _hour_to_dt(base_day: datetime, hour_float: float) -> datetime:
    hh = int(hour_float)
    mm = int(round((hour_float - hh) * 60))
    if mm >= 60:
        hh += 1
        mm = 0
    return base_day.replace(hour=min(23, hh), minute=mm, second=0, microsecond=0)


def integrate_hourly_drain(
    start: datetime,
    end: datetime,
    hourly_profile: dict[int, float],
    current_load_w: float,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
) -> tuple[float, float]:
    """Walk forward hour-by-hour, integrating energy drain. Returns (soc_drop_pct, total_wh)."""
    if battery_capacity_wh <= 0:
        raise ValueError("battery_capacity_wh must be positive")
    total_wh = 0.0
    cursor = start

    while cursor < end:
        next_hour = (cursor + timedelta(hours=1)).replace(
            minute=0, second=0, microsecond=0
        )
        segment_end = min(next_hour, end)
        segment_hours = (segment_end - cursor).total_seconds() / 3600

        hour = cursor.hour
        load_w = (
            current_load_w
            if cursor == start
            else hourly_profile.get(hour, current_load_w)
        )
        total_wh += max(0.0, load_w) * segment_hours
        cursor = segment_end

    total_soc_drop = (total_wh / battery_capacity_wh) * 100.0
    return total_soc_drop, total_wh


def find_empty_time(
    start: datetime,
    end: datetime,
    starting_soc: float,
    hourly_profile: dict[int, float],
    current_load_w: float,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
    safety_cutoff: float = BATTERY_SAFETY_CUTOFF,
) -> datetime | None:
    """Walk forward to find when SOC hits safety_cutoff. Returns None if it won't."""
    if battery_capacity_wh <= 0:
        raise ValueError("battery_capacity_wh must be positive")
    usable_soc = max(0.0, starting_soc - safety_cutoff)
    if usable_soc <= 0.0:
        return start
    usable_wh = (usable_soc / 100.0) * battery_capacity_wh
    consumed_wh = 0.0
    cursor = start

    while cursor < end:
        next_hour = (cursor + timedelta(hours=1)).replace(
            minute=0, second=0, microsecond=0
        )
        segment_end = min(next_hour, end)
        segment_hours = (segment_end - cursor).total_seconds() / 3600

        hour = cursor.hour
        load_w = max(
            0.0,
            current_load_w
            if cursor == start
            else hourly_profile.get(hour, current_load_w),
        )

        segment_wh = load_w * segment_hours
        if segment_wh > 0 and consumed_wh + segment_wh >= usable_wh:
            remaining_wh = usable_wh - consumed_wh
            hours_into_segment = remaining_wh / load_w
            return cursor + timedelta(hours=hours_into_segment)

        consumed_wh += segment_wh
        cursor = segment_end

    return None


def forecast_battery(
    soc: float,
    load_power_w: float,
    pv_power_w: float,
    battery_power_w: float,
    is_charging: bool,
    now: datetime | None = None,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
    cloud_cover: float = 50.0,
    safety_cutoff: float = BATTERY_SAFETY_CUTOFF,
) -> BatteryForecast:
    """Real-time forecast: will the battery last until solar becomes usable?"""
    if battery_capacity_wh <= 0:
        raise ValueError("battery_capacity_wh must be positive")
    if now is None:
        now = datetime.now()

    tomorrow = now + timedelta(days=1)
    sunrise_today, sunset_today = get_sunrise_sunset(now)
    sunrise_tomorrow, _ = get_sunrise_sunset(tomorrow)

    next_sunrise = sunrise_today if now < sunrise_today else sunrise_tomorrow
    hours_until_sunrise = max(0.0, (next_sunrise - now).total_seconds() / 3600)

    usable_hour = estimate_usable_solar_hour(cloud_cover)
    usable_today = _hour_to_dt(now, usable_hour)
    usable_tomorrow = _hour_to_dt(tomorrow, usable_hour)

    # Ensure usable solar is never earlier than sunrise
    if usable_today < sunrise_today:
        usable_today = sunrise_today
    if usable_tomorrow < sunrise_tomorrow:
        usable_tomorrow = sunrise_tomorrow

    if now < usable_today:
        next_usable = usable_today
        hours_until_usable = max(0.0, (next_usable - now).total_seconds() / 3600)
    elif now < sunset_today:
        # Daytime with usable solar already active; next overnight usable solar is tomorrow
        next_usable = usable_tomorrow
        hours_until_usable = 0.0
    else:
        next_usable = usable_tomorrow
        hours_until_usable = max(0.0, (next_usable - now).total_seconds() / 3600)

    is_nighttime = now >= sunset_today or now < sunrise_today
    hourly_profile = _load_hourly_profile()

    if is_charging:
        net_drain_w = 0.0
    elif is_nighttime:
        net_drain_w = max(0.0, load_power_w)
    elif pv_power_w < load_power_w:
        net_drain_w = max(0.0, load_power_w - pv_power_w)
    else:
        net_drain_w = 0.0

    if not is_nighttime and (is_charging or pv_power_w >= load_power_w):
        # Daytime with solar covering or charging battery: project SOC at sunset then overnight
        soc_drop_overnight, _ = integrate_hourly_drain(
            sunset_today, usable_tomorrow, hourly_profile, load_power_w, battery_capacity_wh
        )
        if is_charging and battery_power_w > 0:
            hours_to_sunset = max(0.0, (sunset_today - now).total_seconds() / 3600)
            # Dampen linear extrapolation by 0.65 since PV tapers toward sunset
            soc_gain = (battery_power_w * hours_to_sunset * 0.65 / battery_capacity_wh) * 100.0
            estimated_soc_at_sunset = min(100.0, soc + soc_gain)
        else:
            estimated_soc_at_sunset = soc

        soc_drop_to_sunrise, _ = integrate_hourly_drain(
            sunset_today, sunrise_tomorrow, hourly_profile, load_power_w, battery_capacity_wh
        )
        estimated_soc_at_sunrise = max(0.0, estimated_soc_at_sunset - soc_drop_to_sunrise)
        estimated_soc_at_usable = max(0.0, estimated_soc_at_sunset - soc_drop_overnight)
        will_deplete = estimated_soc_at_usable < safety_cutoff
        risk_level = _classify_risk(estimated_soc_at_usable, safety_cutoff, watch_margin=10.0)
        empty_time = find_empty_time(
            sunset_today,
            usable_tomorrow,
            estimated_soc_at_sunset,
            hourly_profile,
            load_power_w,
            battery_capacity_wh,
            safety_cutoff=safety_cutoff,
        )
        hours_until_empty = (
            max(0.0, (empty_time - now).total_seconds() / 3600)
            if empty_time is not None
            else float("inf")
        )
    else:
        # Nighttime or daytime net deficit: integrate from now until next_usable
        drain_load = net_drain_w if net_drain_w > 0 else load_power_w
        if now < sunrise_today:
            soc_drop_sunrise, _ = integrate_hourly_drain(
                now, sunrise_today, hourly_profile, drain_load, battery_capacity_wh
            )
            estimated_soc_at_sunrise = soc - soc_drop_sunrise
        else:
            soc_drop_sunrise, _ = integrate_hourly_drain(
                now, next_sunrise, hourly_profile, drain_load, battery_capacity_wh
            )
            estimated_soc_at_sunrise = soc - soc_drop_sunrise

        soc_drop_usable, _ = integrate_hourly_drain(
            now, next_usable, hourly_profile, drain_load, battery_capacity_wh
        )
        estimated_soc_at_usable = soc - soc_drop_usable

        empty_time = find_empty_time(
            now,
            next_usable,
            soc,
            hourly_profile,
            drain_load,
            battery_capacity_wh,
            safety_cutoff=safety_cutoff,
        )
        if empty_time is not None:
            hours_until_empty = max(0.0, (empty_time - now).total_seconds() / 3600)
        else:
            usable_soc = max(0.0, soc - safety_cutoff)
            usable_wh = (usable_soc / 100.0) * battery_capacity_wh
            hours_until_empty = (
                usable_wh / drain_load if drain_load > 0 else float("inf")
            )

        will_deplete = estimated_soc_at_usable < safety_cutoff
        risk_level = _classify_risk(estimated_soc_at_usable, safety_cutoff, watch_margin=10.0)

    return BatteryForecast(
        current_soc=soc,
        drain_rate_w=net_drain_w,
        hours_until_empty=hours_until_empty,
        hours_until_sunrise=hours_until_sunrise,
        hours_until_usable_solar=hours_until_usable,
        will_deplete=will_deplete,
        estimated_soc_at_sunrise=max(0.0, estimated_soc_at_sunrise),
        estimated_soc_at_usable=max(0.0, estimated_soc_at_usable),
        risk_level=risk_level,
    )


def forecast_overnight(
    current_soc: float,
    avg_overnight_load_w: float,
    tomorrow_cloud_pct: float,
    now: datetime | None = None,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
    safety_cutoff: float = BATTERY_SAFETY_CUTOFF,
    hourly_profile_override: dict[int, float] | None = None,
) -> OvernightForecast:
    """Predict whether the battery will survive through the current/upcoming overnight period.

    Handles both evening calls (models tonight's sunset -> tomorrow morning usable solar)
    AND after-midnight / early-morning calls (models now -> today morning usable solar).
    """
    if battery_capacity_wh <= 0:
        raise ValueError("battery_capacity_wh must be positive")
    if now is None:
        now = datetime.now()

    sunrise_today, sunset_today = get_sunrise_sunset(now)
    usable_hour = estimate_usable_solar_hour(tomorrow_cloud_pct)
    usable_today = _hour_to_dt(now, usable_hour)
    if usable_today < sunrise_today:
        usable_today = sunrise_today

    if now < usable_today:
        # After midnight / early morning: finish the CURRENT night through today's morning solar
        drain_start = now
        usable_solar_time = usable_today
    else:
        # Daytime / evening: model tonight's sunset (or now if past sunset) -> tomorrow morning
        tomorrow = now + timedelta(days=1)
        sunrise_tomorrow, _ = get_sunrise_sunset(tomorrow)
        usable_solar_time = _hour_to_dt(tomorrow, usable_hour)
        if usable_solar_time < sunrise_tomorrow:
            usable_solar_time = sunrise_tomorrow
        drain_start = now if now > sunset_today else sunset_today

    hours_on_battery = max(0.0, (usable_solar_time - drain_start).total_seconds() / 3600)

    hourly_profile = (
        hourly_profile_override
        if hourly_profile_override is not None
        else _load_hourly_profile()
    )
    soc_drop_pct, energy_needed_wh = integrate_hourly_drain(
        drain_start,
        usable_solar_time,
        hourly_profile,
        avg_overnight_load_w,
        battery_capacity_wh,
    )

    energy_available_wh = (
        max(0.0, (current_soc - safety_cutoff) / 100.0) * battery_capacity_wh
    )
    surplus_deficit_wh = energy_available_wh - energy_needed_wh
    estimated_soc_at_10am = current_soc - soc_drop_pct

    empty_time_dt = find_empty_time(
        drain_start,
        usable_solar_time,
        current_soc,
        hourly_profile,
        avg_overnight_load_w,
        battery_capacity_wh,
        safety_cutoff=safety_cutoff,
    )
    estimated_empty_time = empty_time_dt.strftime("%H:%M") if empty_time_dt else "N/A"
    will_survive = estimated_soc_at_10am >= safety_cutoff
    risk_level = _classify_risk(estimated_soc_at_10am, safety_cutoff, watch_margin=15.0)

    if risk_level == "ok":
        action_needed = "All good. Battery will comfortably last through the night."
    elif risk_level == "watch":
        action_needed = (
            (
                f"Marginal. Consider reducing overnight load. "
                f"Current load: {avg_overnight_load_w:.0f}W. "
                f"Target {energy_available_wh / hours_on_battery:.0f}W or lower for safety."
            )
            if hours_on_battery > 0
            else "Monitoring."
        )
    elif risk_level == "warning":
        safe_load = (
            energy_available_wh / hours_on_battery if hours_on_battery > 0 else 0.0
        )
        action_needed = (
            f"WARNING: Low morning margin (est. {max(0.0, estimated_soc_at_10am):.0f}% SOC). "
            f"Reduce load to {safe_load:.0f}W or below to preserve safety buffer."
        )
    else:
        action_needed = (
            f"CRITICAL: Battery WILL reach cutoff at {estimated_empty_time}. "
            f"Deficit: {abs(surplus_deficit_wh):.0f}Wh. "
            f"Shut down non-essential loads immediately. "
            f"No usable solar until ~{usable_solar_time.strftime('%H:%M')}."
        )

    return OvernightForecast(
        generated_at=now.isoformat(),
        soc_at_sunset=current_soc,
        avg_overnight_load_w=avg_overnight_load_w,
        tomorrow_cloud_pct=tomorrow_cloud_pct,
        tomorrow_usable_solar_hour=usable_hour,
        hours_on_battery=hours_on_battery,
        energy_needed_wh=energy_needed_wh,
        energy_available_wh=energy_available_wh,
        surplus_deficit_wh=surplus_deficit_wh,
        estimated_soc_at_10am=max(0.0, estimated_soc_at_10am),
        estimated_empty_time=estimated_empty_time,
        will_survive=will_survive,
        risk_level=risk_level,
        action_needed=action_needed,
    )


def simulate_scenario(
    current_soc: float,
    avg_overnight_load_w: float,
    tomorrow_cloud_pct: float = 50.0,
    extra_capacity_wh: float = 0.0,
    load_delta_w: float = 0.0,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
    safety_cutoff: float = BATTERY_SAFETY_CUTOFF,
    now: datetime | None = None,
    baseline_cloud_pct: float | None = None,
) -> ScenarioSimulation:
    """Run a what-if simulation comparing baseline vs capacity/load/weather adjustments."""
    if battery_capacity_wh <= 0:
        raise ValueError("battery_capacity_wh must be positive")
    base_profile = _load_hourly_profile()
    base_clouds = tomorrow_cloud_pct if baseline_cloud_pct is None else baseline_cloud_pct
    baseline = forecast_overnight(
        current_soc=current_soc,
        avg_overnight_load_w=avg_overnight_load_w,
        tomorrow_cloud_pct=base_clouds,
        now=now,
        battery_capacity_wh=battery_capacity_wh,
        safety_cutoff=safety_cutoff,
        hourly_profile_override=base_profile,
    )

    sim_capacity = max(1000.0, battery_capacity_wh + extra_capacity_wh)
    if load_delta_w == 0.0:
        sim_load = avg_overnight_load_w
        sim_profile = base_profile
    else:
        sim_load = max(0.0, avg_overnight_load_w + load_delta_w)
        sim_profile = {h: max(0.0, w + load_delta_w) for h, w in base_profile.items()}

    simulated = forecast_overnight(
        current_soc=current_soc,
        avg_overnight_load_w=sim_load,
        tomorrow_cloud_pct=tomorrow_cloud_pct,
        now=now,
        battery_capacity_wh=sim_capacity,
        safety_cutoff=safety_cutoff,
        hourly_profile_override=sim_profile,
    )

    soc_gain = simulated.estimated_soc_at_10am - baseline.estimated_soc_at_10am
    surplus_gain = simulated.surplus_deficit_wh - baseline.surplus_deficit_wh
    outage_prevented = (not baseline.will_survive) and simulated.will_survive

    if outage_prevented:
        summary = (
            f"Outage prevented! Morning SOC improves from "
            f"{baseline.estimated_soc_at_10am:.1f}% ({baseline.risk_level}) to "
            f"{simulated.estimated_soc_at_10am:.1f}% ({simulated.risk_level})."
        )
    else:
        summary = (
            f"Morning SOC shifts from {baseline.estimated_soc_at_10am:.1f}% to "
            f"{simulated.estimated_soc_at_10am:.1f}% ({soc_gain:+.1f}%), "
            f"surplus change {surplus_gain:+.0f}Wh."
        )

    return ScenarioSimulation(
        baseline=baseline,
        simulated=simulated,
        extra_capacity_wh=extra_capacity_wh,
        load_delta_w=load_delta_w,
        cloud_cover_pct=tomorrow_cloud_pct,
        soc_gain_at_usable_pct=soc_gain,
        surplus_gain_wh=surplus_gain,
        outage_prevented=outage_prevented,
        summary=summary,
    )
