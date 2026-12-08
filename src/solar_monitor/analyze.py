#!/usr/bin/env python3
"""Analyze historical data: find low-SOC cutoff events, back-predict, and identify risk patterns."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any

from solar_monitor.database import get_db, init_db

logger = logging.getLogger(__name__)

SAFETY_CUTOFF = float(os.getenv("BATTERY_SAFETY_CUTOFF", "20.0"))
_TS_NORM = "replace(substr(timestamp, 1, 19), 'T', ' ')"


def _parse_ts(raw: str) -> datetime:
    return datetime.fromisoformat(raw[:19].replace(" ", "T"))


def find_outages(
    safety_cutoff: float = SAFETY_CUTOFF,
    adapter: str | None = None,
    max_gap_seconds: int = 2100,
) -> list[dict[str, Any]]:
    """Find contiguous periods where SOC stayed at or below safety_cutoff.

    Scans all SOC-bearing readings in chronological order so intervening recoveries
    above ``safety_cutoff`` cleanly split separate events, and supports 5-, 15-,
    and 30-minute sampling cadences via ``max_gap_seconds`` (default 35 min).
    """
    clauses = ["soc IS NOT NULL"]
    params: list[Any] = []
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)

    with get_db() as conn:
        rows = conn.execute(
            f"""
            SELECT timestamp, soc, pv_power, load_power
            FROM readings
            WHERE {' AND '.join(clauses)}
            ORDER BY {_TS_NORM}
            """,
            params,
        ).fetchall()

    if not rows:
        return []

    outages: list[dict[str, Any]] = []
    current_outage: dict[str, Any] | None = None

    for row in rows:
        ts = _parse_ts(row["timestamp"])
        soc = float(row["soc"])

        if soc <= safety_cutoff:
            if current_outage is None:
                current_outage = {
                    "start": ts,
                    "end": ts,
                    "min_soc": soc,
                    "readings": 1,
                }
            elif (ts - current_outage["end"]).total_seconds() <= max_gap_seconds:
                current_outage["end"] = ts
                current_outage["min_soc"] = min(current_outage["min_soc"], soc)
                current_outage["readings"] += 1
            else:
                outages.append(current_outage)
                current_outage = {
                    "start": ts,
                    "end": ts,
                    "min_soc": soc,
                    "readings": 1,
                }
        else:
            # Intervening recovery above cutoff closes the current outage period
            if current_outage is not None:
                outages.append(current_outage)
                current_outage = None

    if current_outage is not None:
        outages.append(current_outage)

    return outages


def back_predict_outage(
    outage: dict[str, Any],
    safety_cutoff: float = SAFETY_CUTOFF,
    adapter: str | None = None,
) -> dict[str, Any]:
    """Look back at the evening before an outage to identify root causes."""
    outage_start: datetime = outage["start"]
    # Always look at the preceding evening (previous calendar day if before 18:00)
    evening_date = (
        outage_start - timedelta(days=1) if outage_start.hour < 18 else outage_start
    )

    adapter_clause = " AND adapter = ?" if adapter else ""
    adapter_params: tuple[Any, ...] = (adapter,) if adapter else ()

    t_6pm_start = evening_date.strftime("%Y-%m-%d 17:30:00")
    t_6pm_end = evening_date.strftime("%Y-%m-%d 18:30:00")
    t_10pm_start = evening_date.strftime("%Y-%m-%d 21:30:00")
    t_10pm_end = evening_date.strftime("%Y-%m-%d 22:30:00")
    t_18_start = evening_date.strftime("%Y-%m-%d 18:00:00")
    t_16_start = evening_date.strftime("%Y-%m-%d 16:00:00")
    t_outage_start = outage_start.strftime("%Y-%m-%d %H:%M:%S")
    t_outage_end = outage["end"].strftime("%Y-%m-%d %H:%M:%S")

    with get_db() as conn:
        soc_6pm = conn.execute(
            f"""
            SELECT soc FROM readings
            WHERE {_TS_NORM} BETWEEN ? AND ?
            AND soc IS NOT NULL {adapter_clause}
            ORDER BY ABS(strftime('%s', {_TS_NORM}) - strftime('%s', ?))
            LIMIT 1
            """,
            (t_6pm_start, t_6pm_end, *adapter_params, evening_date.strftime("%Y-%m-%d 18:00:00")),
        ).fetchone()

        soc_10pm = conn.execute(
            f"""
            SELECT soc FROM readings
            WHERE {_TS_NORM} BETWEEN ? AND ?
            AND soc IS NOT NULL {adapter_clause}
            ORDER BY ABS(strftime('%s', {_TS_NORM}) - strftime('%s', ?))
            LIMIT 1
            """,
            (t_10pm_start, t_10pm_end, *adapter_params, evening_date.strftime("%Y-%m-%d 22:00:00")),
        ).fetchone()

        avg_load = conn.execute(
            f"""
            SELECT AVG(load_power) as avg_load, MAX(load_power) as peak_load
            FROM readings
            WHERE {_TS_NORM} BETWEEN ? AND ?
            AND load_power > 0 {adapter_clause}
            """,
            (t_18_start, t_outage_start, *adapter_params),
        ).fetchone()

        # Compute true ~1-hour SOC drops using actual timestamp windows (cadence-agnostic)
        soc_rows = conn.execute(
            f"""
            SELECT timestamp, soc
            FROM readings
            WHERE {_TS_NORM} BETWEEN ? AND ?
            AND soc IS NOT NULL {adapter_clause}
            ORDER BY {_TS_NORM}
            """,
            (t_16_start, t_outage_start, *adapter_params),
        ).fetchall()

        max_drop = None
        parsed = [(_parse_ts(r["timestamp"]), float(r["soc"]), r["timestamp"]) for r in soc_rows]
        for idx, (ts_a, soc_a, raw_a) in enumerate(parsed):
            for ts_b, soc_b, _ in parsed[idx + 1 :]:
                dt_min = (ts_b - ts_a).total_seconds() / 60.0
                if 45.0 <= dt_min <= 75.0:
                    drop = soc_a - soc_b
                    if drop > 0 and (max_drop is None or drop > max_drop["drop_1h"]):
                        max_drop = {"timestamp": raw_a, "soc": soc_a, "drop_1h": round(drop, 1)}
                    break
                if dt_min > 75.0:
                    break

        recovery = conn.execute(
            f"""
            SELECT timestamp, soc FROM readings
            WHERE {_TS_NORM} > ?
            AND soc IS NOT NULL AND soc > ? {adapter_clause}
            ORDER BY {_TS_NORM}
            LIMIT 1
            """,
            (t_outage_end, safety_cutoff, *adapter_params),
        ).fetchone()

    duration_hours = (outage["end"] - outage["start"]).total_seconds() / 3600
    recovery_time = _parse_ts(recovery["timestamp"]) if recovery else None
    total_downtime = (
        (recovery_time - outage["start"]).total_seconds() / 3600
        if recovery_time
        else None
    )

    return {
        "outage_start": outage["start"].strftime("%Y-%m-%d %H:%M"),
        "outage_end": outage["end"].strftime("%Y-%m-%d %H:%M"),
        "min_soc": outage["min_soc"],
        "duration_hours": round(duration_hours, 1),
        "recovery_time": recovery_time.strftime("%H:%M") if recovery_time else "unknown",
        "total_downtime_hours": round(total_downtime, 1) if total_downtime else None,
        "soc_at_6pm": soc_6pm["soc"] if soc_6pm else None,
        "soc_at_10pm": soc_10pm["soc"] if soc_10pm else None,
        "avg_overnight_load_w": round(avg_load["avg_load"], 0)
        if avg_load and avg_load["avg_load"]
        else None,
        "peak_overnight_load_w": round(avg_load["peak_load"], 0)
        if avg_load and avg_load["peak_load"]
        else None,
        "fastest_drop": max_drop,
    }


def analyze_risk_patterns(
    safety_cutoff: float = SAFETY_CUTOFF, adapter: str | None = None
) -> list[dict[str, Any]]:
    """Analyze evening 6pm SOC vs overnight minimum SOC (one deduplicated record per night)."""
    adapter_clause = " AND adapter = ?" if adapter else ""
    adapter_params: tuple[Any, ...] = (adapter,) if adapter else ()

    with get_db() as conn:
        evenings = conn.execute(
            f"""
            SELECT
                date(timestamp) as date,
                AVG(soc) as soc,
                AVG(load_power) as load_power
            FROM readings
            WHERE CAST(strftime('%H', timestamp) AS INTEGER) = 18
            AND soc IS NOT NULL {adapter_clause}
            GROUP BY date(timestamp)
            ORDER BY date(timestamp)
            """,
            adapter_params,
        ).fetchall()

        results: list[dict[str, Any]] = []
        for row in evenings:
            date = row["date"]
            next_day = (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=1)).strftime(
                "%Y-%m-%d 12:00:00"
            )
            next_morning = conn.execute(
                f"""
                SELECT MIN(soc) as min_soc, COUNT(*) as samples
                FROM readings
                WHERE {_TS_NORM} BETWEEN ? AND ?
                AND soc IS NOT NULL {adapter_clause}
                """,
                (f"{date} 20:00:00", next_day, *adapter_params),
            ).fetchone()

            # Require actual overnight telemetry before classifying a night as safe or outage
            if not next_morning or not next_morning["samples"] or next_morning["min_soc"] is None:
                continue

            had_outage = float(next_morning["min_soc"]) <= safety_cutoff
            results.append(
                {
                    "date": date,
                    "soc_6pm": round(float(row["soc"]), 1),
                    "load_6pm": round(float(row["load_power"] or 0.0), 1),
                    "had_outage": had_outage,
                    "next_morning_min_soc": float(next_morning["min_soc"]),
                }
            )

    return results


def get_analysis_report(
    safety_cutoff: float = SAFETY_CUTOFF, adapter: str | None = None
) -> dict[str, Any]:
    """Return a structured outage & risk-pattern report for CLI, REST API, and MCP."""
    init_db()
    raw_outages = find_outages(safety_cutoff=safety_cutoff, adapter=adapter)
    outages = [
        back_predict_outage(o, safety_cutoff=safety_cutoff, adapter=adapter)
        for o in raw_outages
    ]
    patterns = analyze_risk_patterns(safety_cutoff=safety_cutoff, adapter=adapter)

    outage_nights = [p for p in patterns if p["had_outage"]]
    safe_nights = [p for p in patterns if not p["had_outage"]]

    summary: dict[str, Any] = {
        "safety_cutoff_pct": safety_cutoff,
        "outages_count": len(outages),
        "analyzed_nights": len(patterns),
        "outage_nights_count": len(outage_nights),
        "safe_nights_count": len(safe_nights),
        "avg_6pm_soc_outage_nights": (
            round(sum(p["soc_6pm"] for p in outage_nights) / len(outage_nights), 1)
            if outage_nights
            else None
        ),
        "avg_6pm_soc_safe_nights": (
            round(sum(p["soc_6pm"] for p in safe_nights) / len(safe_nights), 1)
            if safe_nights
            else None
        ),
        "recommended_6pm_alert_threshold_pct": None,
    }

    if outage_nights and safe_nights:
        min_safe = min(p["soc_6pm"] for p in safe_nights)
        max_outage = max(p["soc_6pm"] for p in outage_nights)
        summary["lowest_safe_6pm_soc"] = min_safe
        summary["highest_outage_6pm_soc"] = max_outage
        if max_outage < min_safe:
            summary["recommended_6pm_alert_threshold_pct"] = round(
                (min_safe + max_outage) / 2.0, 1
            )

    return {
        "summary": summary,
        "outages": outages,
        "risk_patterns": patterns,
    }


def print_report(safety_cutoff: float = SAFETY_CUTOFF, adapter: str | None = None) -> None:
    """Print a full human-readable analysis report."""
    report = get_analysis_report(safety_cutoff=safety_cutoff, adapter=adapter)
    outages = report["outages"]
    summary = report["summary"]

    print("\n" + "=" * 70)
    print("  SOLAR MONITOR — HISTORICAL OUTAGE ANALYSIS")
    print("=" * 70)
    print(f"\n  OUTAGES FOUND: {summary['outages_count']}")

    if not outages:
        print(f"  No outages detected (SOC never hit {summary['safety_cutoff_pct']:.0f}%)!")
    else:
        for i, bp in enumerate(outages, 1):
            print(f"\n  --- Outage #{i} ---")
            print(f"  When:       {bp['outage_start']} -> {bp['outage_end']}")
            print(f"  Min SOC:    {bp['min_soc']}%")
            print(f"  Duration:   {bp['duration_hours']}h (recovered at {bp['recovery_time']})")
            print(f"  SOC 6pm/10pm: {bp['soc_at_6pm']}% / {bp['soc_at_10pm']}%")
            print(
                f"  Load avg/peak: {bp['avg_overnight_load_w']}W / {bp['peak_overnight_load_w']}W"
            )

    print(
        f"\n  Analyzed nights: {summary['analyzed_nights']} "
        f"(safe: {summary['safe_nights_count']}, outage: {summary['outage_nights_count']})"
    )
    if summary.get("recommended_6pm_alert_threshold_pct") is not None:
        print(
            f"  Recommended 6pm alert threshold: "
            f"{summary['recommended_6pm_alert_threshold_pct']:.0f}%"
        )
    print("=" * 70 + "\n")


def main() -> None:
    from solar_monitor import load_env

    load_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    print_report()


if __name__ == "__main__":
    main()
