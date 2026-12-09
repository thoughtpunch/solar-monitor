"""Time-of-Use (TOU) tariff & 24-hour battery schedule planner (inspired by EMHASS & Predbat).

Pure-Python, zero-SciPy greedy lookahead optimizer that compares baseline
self-consumption against TOU-aware charging/peak-shaving and computes exact
hourly actions, projected SOC curve, recommended backup reserve %, and dollar savings.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from solar_monitor.irradiance import IrradianceForecast


@dataclass
class TOUHourPlan:
    hour: int
    timestamp: str
    tariff_tier: str  # "off_peak", "mid_peak", "peak"
    import_rate: float
    export_rate: float
    predicted_pv_w: float
    expected_load_w: float
    action: str  # "grid_charge", "self_consume", "discharge_peak", "export_surplus"
    projected_soc_pct: float
    grid_import_kwh: float
    grid_export_kwh: float
    hour_cost: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tier_for_hour(
    hour: int,
    peak_hours: set[int],
    off_peak_hours: set[int],
) -> str:
    if hour in peak_hours:
        return "peak"
    if hour in off_peak_hours:
        return "off_peak"
    return "mid_peak"


def plan_tou_schedule(
    *,
    current_soc: float,
    battery_capacity_wh: float = 15000.0,
    safety_cutoff_pct: float = 20.0,
    max_charge_w: float = 3500.0,
    off_peak_rate: float = 0.12,
    mid_peak_rate: float = 0.24,
    peak_rate: float = 0.45,
    export_rate: float = 0.08,
    peak_hours: list[int] | None = None,
    off_peak_hours: list[int] | None = None,
    hourly_load_w: dict[int, float] | None = None,
    irradiance: IrradianceForecast | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute a 24-hour TOU charge/discharge schedule and estimated cost savings."""
    if battery_capacity_wh <= 0:
        raise ValueError("battery_capacity_wh must be positive")

    peak_set = set(peak_hours if peak_hours is not None else [16, 17, 18, 19, 20])
    off_peak_set = set(
        off_peak_hours if off_peak_hours is not None else [0, 1, 2, 3, 4, 5, 6, 22, 23]
    )
    default_loads = hourly_load_w or {
        0: 400, 1: 375, 2: 360, 3: 350, 4: 345, 5: 350,
        6: 480, 7: 650, 8: 800, 9: 680, 10: 600, 11: 600,
        12: 650, 13: 650, 14: 680, 15: 750, 16: 950, 17: 1150,
        18: 1300, 19: 1200, 20: 1000, 21: 800, 22: 600, 23: 480,
    }

    dt0 = (now or datetime.now()).replace(minute=0, second=0, microsecond=0)
    pv_by_idx: list[float] = []
    if irradiance and irradiance.hourly:
        by_ts_hour = {p.timestamp[:13]: p.predicted_pv_w for p in irradiance.hourly}
        by_clock_hour = {p.hour: p.predicted_pv_w for p in irradiance.hourly}
        for i in range(24):
            dt_i = dt0 + timedelta(hours=i)
            key = dt_i.strftime("%Y-%m-%dT%H")
            if key in by_ts_hour:
                pv_by_idx.append(by_ts_hour[key])
            elif dt_i.hour in by_clock_hour:
                pv_by_idx.append(by_clock_hour[dt_i.hour])
            else:
                pv_by_idx.append(0.0)
    else:
        pv_by_idx = [0.0] * 24

    def _rate(tier: str) -> float:
        if tier == "peak":
            return peak_rate
        if tier == "off_peak":
            return off_peak_rate
        return mid_peak_rate

    # Total peak energy deficit across upcoming peak hours (determines off-peak pre-charge target)
    peak_deficit_wh = 0.0
    for i in range(24):
        h = (dt0 + timedelta(hours=i)).hour
        if h in peak_set:
            peak_deficit_wh += max(0.0, default_loads.get(h, 600.0) - pv_by_idx[i])

    # Worth evaluating off-peak grid-charging if tariff spread covers ~12% round-trip battery loss
    tariff_spread_profitable = (peak_rate * 0.88) > off_peak_rate
    target_precharge_soc = min(
        95.0,
        safety_cutoff_pct + (peak_deficit_wh / battery_capacity_wh) * 100.0 + 10.0,
    )

    def _simulate(enable_tou: bool) -> tuple[list[TOUHourPlan], float]:
        soc = max(0.0, min(100.0, float(current_soc)))
        total_cost = 0.0
        plan: list[TOUHourPlan] = []

        for i in range(24):
            dt = dt0 + timedelta(hours=i)
            h = dt.hour
            tier = _tier_for_hour(h, peak_set, off_peak_set)
            imp_rate = _rate(tier)
            pv_w = pv_by_idx[i]
            load_w = float(default_loads.get(h, 600.0))

            grid_import_wh = 0.0
            grid_export_wh = 0.0
            action = "self_consume"

            net_w = pv_w - load_w
            if net_w >= 0:
                # Solar covers load; charge battery first, export overflow
                room_wh = ((100.0 - soc) / 100.0) * battery_capacity_wh
                charge_wh = min(net_w, room_wh, max_charge_w)
                soc += (charge_wh / battery_capacity_wh) * 100.0
                overflow = max(0.0, net_w - charge_wh)
                grid_export_wh = overflow
                action = "export_surplus" if overflow > 100.0 else "self_consume"
            else:
                deficit_wh = abs(net_w)
                if enable_tou and tier == "off_peak" and tariff_spread_profitable:
                    # Preserve battery for peak & top up to precharge target at cheap off-peak rate
                    grid_import_wh = deficit_wh
                    if soc < target_precharge_soc:
                        need_wh = ((target_precharge_soc - soc) / 100.0) * battery_capacity_wh
                        chg_wh = min(need_wh, max_charge_w)
                        soc += (chg_wh / battery_capacity_wh) * 100.0
                        grid_import_wh += chg_wh
                        action = "grid_charge"
                    else:
                        action = "self_consume"
                else:
                    usable_wh = max(0.0, (soc - safety_cutoff_pct) / 100.0) * battery_capacity_wh
                    from_batt = min(deficit_wh, usable_wh)
                    soc -= (from_batt / battery_capacity_wh) * 100.0
                    grid_import_wh = max(0.0, deficit_wh - from_batt)
                    action = "discharge_peak" if (tier == "peak" and from_batt > 0) else "self_consume"

            imp_kwh = grid_import_wh / 1000.0
            exp_kwh = grid_export_wh / 1000.0
            cost = imp_kwh * imp_rate - exp_kwh * export_rate
            total_cost += cost

            plan.append(
                TOUHourPlan(
                    hour=h,
                    timestamp=dt.isoformat(timespec="seconds"),
                    tariff_tier=tier,
                    import_rate=imp_rate,
                    export_rate=export_rate,
                    predicted_pv_w=round(pv_w, 1),
                    expected_load_w=round(load_w, 1),
                    action=action,
                    projected_soc_pct=round(soc, 1),
                    grid_import_kwh=round(imp_kwh, 3),
                    grid_export_kwh=round(exp_kwh, 3),
                    hour_cost=round(cost, 4),
                )
            )
        return plan, total_cost

    baseline_plan, baseline_cost = _simulate(enable_tou=False)
    tou_plan, tou_cost = _simulate(enable_tou=True)

    # Never recommend a TOU plan that costs more than baseline self-consumption
    if tariff_spread_profitable and tou_cost < baseline_cost - 1e-4:
        selected_plan = tou_plan
        optimized_cost = tou_cost
        savings = baseline_cost - optimized_cost
        recommended_strategy = "tou_arbitrage"
    else:
        selected_plan = baseline_plan
        optimized_cost = baseline_cost
        savings = 0.0
        recommended_strategy = "self_consumption"

    arbitrage_profitable = recommended_strategy == "tou_arbitrage"
    charge_hours = [p.hour for p in selected_plan if p.action == "grid_charge"]
    recommended_reserve = (
        round(min(80.0, max(safety_cutoff_pct, target_precharge_soc * 0.6)), 0)
        if arbitrage_profitable and charge_hours
        else safety_cutoff_pct
    )

    return {
        "arbitrage_profitable": arbitrage_profitable,
        "recommended_strategy": recommended_strategy,
        "tariff": {
            "off_peak_rate": off_peak_rate,
            "mid_peak_rate": mid_peak_rate,
            "peak_rate": peak_rate,
            "export_rate": export_rate,
            "peak_hours": sorted(peak_set),
            "off_peak_hours": sorted(off_peak_set),
        },
        "summary": {
            "baseline_24h_cost": round(baseline_cost, 2),
            "optimized_24h_cost": round(optimized_cost, 2),
            "estimated_24h_savings": round(savings, 2),
            "estimated_annual_savings": round(max(0.0, savings) * 365.0, 2),
            "target_precharge_soc_pct": round(target_precharge_soc, 1),
            "recommended_backup_reserve_pct": recommended_reserve,
            "recommended_grid_charge_hours": charge_hours,
        },
        "schedule": [p.to_dict() for p in selected_plan],
    }
