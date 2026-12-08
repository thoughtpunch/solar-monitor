"""Solar surplus & EV / smart-appliance load advisor (inspired by evcc).

Evaluates real-time solar surplus, battery target SOC, and upcoming hourly
irradiance to tell homeowners and AI agents which high-draw loads (EV charger,
dryer, dishwasher, water heater, pool pump) can safely run right now or when
the best upcoming solar window starts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from solar_monitor.irradiance import IrradianceForecast

APPLIANCE_PRESETS_W: dict[str, float] = {
    "ev_level1": 1440.0,
    "ev_level2_16a": 3840.0,
    "ev_level2_32a": 7680.0,
    "dryer": 3000.0,
    "dishwasher": 1500.0,
    "washer": 900.0,
    "water_heater": 4500.0,
    "hvac": 2500.0,
    "pool_pump": 1200.0,
}


@dataclass
class ApplianceEvaluation:
    name: str
    watts: float
    can_run_now: bool
    power_source: str  # "pure_solar_surplus", "solar_plus_battery", "grid_or_defer"
    max_safe_hours_now: float
    recommended_window: str | None
    note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def advise_solar_surplus(
    *,
    soc: float,
    pv_power_w: float,
    load_power_w: float,
    battery_capacity_wh: float = 15000.0,
    target_evening_soc_pct: float = 85.0,
    safety_cutoff_pct: float = 20.0,
    requested_load_w: float | None = None,
    requested_duration_h: float = 1.0,
    irradiance: IrradianceForecast | None = None,
) -> dict[str, Any]:
    """Compute usable solar surplus and evaluate appliances or a custom load request."""
    instant_surplus_w = max(0.0, pv_power_w - load_power_w)
    wh_to_target = max(0.0, (target_evening_soc_pct - soc) / 100.0) * battery_capacity_wh

    # Estimate remaining daytime PV energy if irradiance forecast is provided
    remaining_pv_wh = (
        irradiance.today_remaining_kwh * 1000.0 if irradiance is not None else instant_surplus_w * 3.0
    )

    # Energy safely free for discretionary loads while still reaching target_evening_soc_pct
    battery_headroom_wh = max(0.0, ((soc - safety_cutoff_pct) / 100.0) * battery_capacity_wh)
    if soc >= target_evening_soc_pct:
        usable_surplus_w = instant_surplus_w
        battery_priority = "full_or_above_target"
    elif remaining_pv_wh > wh_to_target + load_power_w * 2.0:
        # Plenty of afternoon sun left to top up battery AND run discretionary loads
        usable_surplus_w = round(instant_surplus_w * 0.75, 1)
        battery_priority = "charging_with_headroom"
    else:
        # Prioritize battery recharge before sunset
        usable_surplus_w = round(max(0.0, instant_surplus_w - max(500.0, wh_to_target / 3.0)), 1)
        battery_priority = "prioritize_battery_charge"

    # Best upcoming solar window from hourly irradiance
    best_window: str | None = None
    if irradiance and irradiance.hourly:
        peak_pt = max(irradiance.hourly[:24], key=lambda p: p.predicted_pv_w)
        if peak_pt.predicted_pv_w > load_power_w + 500:
            best_window = peak_pt.timestamp

    def _eval_load(name: str, watts: float, duration_h: float = 1.0) -> ApplianceEvaluation:
        needed_wh = watts * duration_h
        if usable_surplus_w >= watts:
            return ApplianceEvaluation(
                name=name,
                watts=watts,
                can_run_now=True,
                power_source="pure_solar_surplus",
                max_safe_hours_now=round(max(duration_h, remaining_pv_wh / max(1.0, watts)), 1),
                recommended_window="now",
                note=f"Free solar surplus ({usable_surplus_w:.0f}W) fully covers {watts:.0f}W.",
            )
        # Can run partially on solar + battery if plenty of SOC buffer above target/cutoff
        net_from_batt_w = max(0.0, watts - instant_surplus_w)
        safe_batt_wh = max(0.0, ((soc - max(safety_cutoff_pct + 20.0, 45.0)) / 100.0) * battery_capacity_wh)
        if soc >= 70.0 and net_from_batt_w * duration_h <= safe_batt_wh:
            max_h = round(safe_batt_wh / max(1.0, net_from_batt_w), 1)
            return ApplianceEvaluation(
                name=name,
                watts=watts,
                can_run_now=True,
                power_source="solar_plus_battery",
                max_safe_hours_now=max_h,
                recommended_window="now",
                note=(
                    f"Runnable now using {instant_surplus_w:.0f}W solar + "
                    f"{net_from_batt_w:.0f}W battery (up to ~{max_h:.1f}h safely)."
                ),
            )
        return ApplianceEvaluation(
            name=name,
            watts=watts,
            can_run_now=False,
            power_source="grid_or_defer",
            max_safe_hours_now=0.0,
            recommended_window=best_window,
            note=(
                f"Defer {name} ({watts:.0f}W, {needed_wh:.0f}Wh needed); "
                + (
                    f"best solar window around {best_window}."
                    if best_window
                    else "insufficient solar surplus & battery margin."
                )
            ),
        )

    appliances = [_eval_load(k, w, 1.0).to_dict() for k, w in APPLIANCE_PRESETS_W.items()]
    custom_eval = (
        _eval_load("custom_load", float(requested_load_w), max(0.25, float(requested_duration_h))).to_dict()
        if requested_load_w is not None and requested_load_w > 0
        else None
    )

    # Suggested EV charging current (Amps at 240V Level 2, min 6A J1772 standard)
    ev_amps_240v = int(usable_surplus_w // 240.0)
    recommended_ev_amps = ev_amps_240v if ev_amps_240v >= 6 else 0

    return {
        "instant_surplus_w": round(instant_surplus_w, 1),
        "usable_surplus_w": round(usable_surplus_w, 1),
        "battery_soc_pct": round(soc, 1),
        "target_evening_soc_pct": target_evening_soc_pct,
        "wh_needed_for_battery_target": round(wh_to_target, 1),
        "battery_headroom_wh": round(battery_headroom_wh, 1),
        "battery_priority": battery_priority,
        "recommended_ev_amps_240v": recommended_ev_amps,
        "best_upcoming_window": best_window,
        "custom_load": custom_eval,
        "appliances": appliances,
    }
