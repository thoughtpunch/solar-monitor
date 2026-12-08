"""Automated solar & battery fault diagnostics engine (inspired by solarnetwork-mcp & Sunalyzer).

Analyzes live telemetry, expected irradiance, and SQLite history to surface
actionable system health findings: PV underperformance, phantom overnight loads,
stale telemetry, thermal warnings, SOC sensor flatlines, and recurring cutoffs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from solar_monitor.analyze import find_outages
from solar_monitor.database import get_average_nighttime_load, get_recent_readings
from solar_monitor.irradiance import IrradianceForecast
from solar_monitor.models import PowerFlow, SystemInfo


@dataclass
class DiagnosticFinding:
    code: str
    severity: str  # "info", "warning", "critical"
    title: str
    detail: str
    recommendation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def diagnose_system(
    *,
    flow: PowerFlow,
    info: SystemInfo,
    irradiance: IrradianceForecast | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run health & anomaly diagnostics across live flow, irradiance, and SQLite history."""
    dt = now or datetime.now()
    findings: list[DiagnosticFinding] = []
    score = 100

    # 1. Thermal checks (inverter & battery)
    if flow.battery_temp_c is not None and flow.battery_temp_c >= 42.0:
        sev = "critical" if flow.battery_temp_c >= 48.0 else "warning"
        score -= 25 if sev == "critical" else 12
        findings.append(
            DiagnosticFinding(
                code="high_battery_temp",
                severity=sev,
                title=f"Elevated Battery Temperature ({flow.battery_temp_c:.1f}°C)",
                detail="LiFePO4/Li-ion longevity degrades rapidly above 42°C.",
                recommendation="Check battery room ventilation, airflow, and charge C-rate.",
            )
        )

    if flow.inverter_temp_c is not None and flow.inverter_temp_c >= 62.0:
        sev = "critical" if flow.inverter_temp_c >= 72.0 else "warning"
        score -= 20 if sev == "critical" else 10
        findings.append(
            DiagnosticFinding(
                code="high_inverter_temp",
                severity=sev,
                title=f"High Inverter Temperature ({flow.inverter_temp_c:.1f}°C)",
                detail="High inverter heatsink temperatures can trigger thermal derating.",
                recommendation="Inspect inverter cooling fans, dust filters, and ambient shade.",
            )
        )

    # 2. PV underperformance vs expected clear/forecast irradiance
    if irradiance and irradiance.hourly:
        current_expected = irradiance.hourly[0].predicted_pv_w
        if (
            current_expected >= 1200.0
            and flow.soc < 95.0  # Exclude battery-full curtailment
            and flow.pv_power < current_expected * 0.45
        ):
            score -= 18
            ratio = round((flow.pv_power / current_expected) * 100.0, 0)
            findings.append(
                DiagnosticFinding(
                    code="pv_underperformance",
                    severity="warning",
                    title=f"Solar Array Producing {ratio:.0f}% of Expected Output",
                    detail=(
                        f"Live PV is {flow.pv_power:.0f}W vs {current_expected:.0f}W "
                        f"expected from current irradiance ({irradiance.source}) while SOC is {flow.soc:.0f}%."
                    ),
                    recommendation=(
                        "Check for local cloud cover, panel shading/soiling, tripped DC string breaker, "
                        "or inverter MPPT fault."
                    ),
                )
            )

    # 3. Telemetry staleness check
    try:
        flow_dt = datetime.fromisoformat(flow.timestamp[:19].replace(" ", "T"))
        age_min = (dt - flow_dt).total_seconds() / 60.0
        if age_min > 30.0:
            score -= 15
            findings.append(
                DiagnosticFinding(
                    code="stale_telemetry",
                    severity="warning",
                    title=f"Stale Telemetry ({age_min:.0f} min old)",
                    detail=f"Last reading timestamp is {flow.timestamp}.",
                    recommendation="Verify inverter Wi-Fi/Ethernet dongle, local gateway, or cloud API token.",
                )
            )
    except ValueError:
        pass

    # 4. Phantom overnight base load check (from SQLite history)
    avg_night = get_average_nighttime_load(adapter=info.adapter)
    if avg_night > 900.0:
        score -= 10
        findings.append(
            DiagnosticFinding(
                code="high_night_baseload",
                severity="warning",
                title=f"High Overnight Base Load ({avg_night:.0f}W avg)",
                detail=(
                    f"7-day nighttime average load is {avg_night:.0f}W (~{avg_night * 12 / 1000:.1f} kWh/night), "
                    "which consumes a large share of battery capacity before sunrise."
                ),
                recommendation=(
                    "Audit always-on loads (water heaters, mini-splits, dehumidifiers, server racks, pool pumps) "
                    "and shift scheduled runs into peak PV hours (10:00–15:00)."
                ),
            )
        )

    # 5. SOC sensor flatline check across recent readings
    recent = get_recent_readings(hours=12, limit=24, adapter=info.adapter)
    if len(recent) >= 10:
        socs = [float(r["soc"]) for r in recent if r.get("soc") is not None]
        loads = [float(r["load_power"] or 0.0) for r in recent]
        if (
            len(socs) >= 10
            and max(socs) == min(socs)
            and 5.0 < socs[0] < 99.0
            and max(loads) > 300.0
        ):
            score -= 15
            findings.append(
                DiagnosticFinding(
                    code="soc_sensor_flatline",
                    severity="warning",
                    title=f"Battery SOC Stuck at {socs[0]:.1f}% Across {len(socs)} Readings",
                    detail="SOC has not changed despite active home load.",
                    recommendation="Check BMS-to-inverter RS485/CAN communication cable and shunt calibration.",
                )
            )

    # 6. Recurring battery cutoff events
    outages = find_outages(safety_cutoff=info.safety_cutoff_pct, adapter=info.adapter)
    if len(outages) >= 2:
        score -= min(25, len(outages) * 5)
        findings.append(
            DiagnosticFinding(
                code="recurring_cutoff_events",
                severity="critical" if len(outages) >= 5 else "warning",
                title=f"{len(outages)} Historical Battery Cutoff Events Detected",
                detail=f"Battery reached or dropped below {info.safety_cutoff_pct:.0f}% cutoff {len(outages)} times.",
                recommendation=(
                    "Run `solar_analyze_outages` and `solar_simulate_scenario` to evaluate evening load cuts "
                    "or adding battery capacity."
                ),
            )
        )

    score = max(0, min(100, score))
    status = "healthy" if score >= 85 else ("degraded" if score >= 60 else "attention_needed")

    return {
        "adapter": info.adapter,
        "site_id": info.site_id,
        "health_score": score,
        "status": status,
        "findings_count": len(findings),
        "findings": [f.to_dict() for f in findings],
    }
