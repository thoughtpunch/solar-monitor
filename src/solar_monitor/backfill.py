#!/usr/bin/env python3
"""Universal historical data backfill from any supported solar adapter into SQLite."""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Any

from solar_monitor.adapters import (
    BaseSolarAdapter,
    UnsupportedOperationError,
    get_adapter,
)
from solar_monitor.database import get_db, init_db
from solar_monitor.models import HistoricalPoint

logger = logging.getLogger(__name__)

PLANT_CREATED = os.getenv("PLANT_CREATED", "2025-01-01")
REQUEST_DELAY = float(os.getenv("BACKFILL_REQUEST_DELAY", "0.5"))
MAX_BACKFILL_DAYS = 3660  # 10-year safety cap


def _ensure_dedup_index() -> None:
    """Create a per-(timestamp, adapter) unique index, deduplicating legacy rows if needed."""
    with get_db() as conn:
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_readings_ts_adapter "
                "ON readings(timestamp, adapter)"
            )
        except sqlite3.IntegrityError:
            conn.execute(
                """DELETE FROM readings WHERE id NOT IN (
                       SELECT MIN(id) FROM readings GROUP BY timestamp, adapter
                   )"""
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_readings_ts_adapter "
                "ON readings(timestamp, adapter)"
            )


def store_historical_points(
    points: list[HistoricalPoint],
    adapter_name: str = "solark",
    site_id: str = "",
) -> int:
    """Persist normalized HistoricalPoint rows into SQLite; returns actual inserted row count."""
    if not points:
        return 0

    rows = [
        (
            pt.timestamp,
            pt.soc,
            pt.pv_power,
            pt.load_power,
            pt.battery_power,
            pt.grid_power,
            int(pt.is_charging),
            0.0,
            0.0,
            0.0,
            0.0,
            adapter_name,
            site_id,
        )
        for pt in points
    ]

    with get_db() as conn:
        before = conn.total_changes
        conn.executemany(
            """INSERT OR IGNORE INTO readings
               (timestamp, soc, pv_power, load_power, battery_power, grid_power,
                is_charging, etoday, emonth, eyear, etotal, adapter, site_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        return conn.total_changes - before


def compute_daily_summaries() -> int:
    """Compute daily summaries using actual timestamp intervals between samples (cadence-agnostic)."""
    with get_db() as conn:
        rows = conn.execute(
            """SELECT timestamp, soc, pv_power, load_power, battery_power, grid_power, is_charging
               FROM readings
               ORDER BY replace(substr(timestamp, 1, 19), 'T', ' ')"""
        ).fetchall()

        by_day: dict[str, list[sqlite3.Row]] = {}
        for r in rows:
            day = str(r["timestamp"])[:10]
            by_day.setdefault(day, []).append(r)

        summaries = []
        for day, day_rows in sorted(by_day.items()):
            pv_kwh = 0.0
            load_kwh = 0.0
            batt_chg_kwh = 0.0
            grid_kwh = 0.0

            timestamps = [
                datetime.fromisoformat(str(r["timestamp"])[:19].replace(" ", "T"))
                for r in day_rows
            ]
            # Infer median step for the final sample of the day (default 5 min)
            deltas = [
                (timestamps[i + 1] - timestamps[i]).total_seconds()
                for i in range(len(timestamps) - 1)
                if 0 < (timestamps[i + 1] - timestamps[i]).total_seconds() <= 3600
            ]
            default_dt_h = (sorted(deltas)[len(deltas) // 2] / 3600.0) if deltas else (5.0 / 60.0)

            for i, r in enumerate(day_rows):
                if i + 1 < len(timestamps):
                    sec = (timestamps[i + 1] - timestamps[i]).total_seconds()
                    dt_h = (sec / 3600.0) if (0 < sec <= 3600) else default_dt_h
                else:
                    dt_h = default_dt_h

                pv_w = float(r["pv_power"] or 0.0)
                load_w = float(r["load_power"] or 0.0)
                batt_w = float(r["battery_power"] or 0.0)
                grid_w = float(r["grid_power"] or 0.0)

                pv_kwh += pv_w * dt_h / 1000.0
                load_kwh += load_w * dt_h / 1000.0
                if r["is_charging"]:
                    batt_chg_kwh += batt_w * dt_h / 1000.0
                grid_kwh += grid_w * dt_h / 1000.0

            socs = [float(r["soc"]) for r in day_rows if r["soc"] is not None]
            loads = [float(r["load_power"] or 0.0) for r in day_rows]
            pvs = [float(r["pv_power"] or 0.0) for r in day_rows]

            summaries.append(
                (
                    day,
                    round(pv_kwh, 3),
                    round(load_kwh, 3),
                    round(batt_chg_kwh, 3),
                    round(grid_kwh, 3),
                    min(socs) if socs else None,
                    max(socs) if socs else None,
                    sum(loads) / len(loads) if loads else 0.0,
                    max(loads) if loads else 0.0,
                    max(pvs) if pvs else 0.0,
                )
            )

        conn.executemany(
            """INSERT OR REPLACE INTO daily_summary
               (date, pv_kwh, load_kwh, battery_charge_kwh, grid_kwh,
                min_soc, max_soc, avg_load_w, peak_load_w, peak_pv_w)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            summaries,
        )
        count = int(conn.execute("SELECT COUNT(*) FROM daily_summary").fetchone()[0])
        logger.info("Computed %d daily summaries", count)
        return count


def backfill(
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    adapter_name: str | None = None,
    adapter: BaseSolarAdapter | None = None,
    request_delay: float | None = None,
) -> dict[str, Any]:
    """Backfill historical telemetry from start_date to end_date into SQLite."""
    init_db()
    _ensure_dedup_index()

    active_adapter = adapter or get_adapter(adapter_name)
    active_adapter.authenticate()
    info = active_adapter.get_system_info()

    start_str = start_date or os.getenv("PLANT_CREATED", PLANT_CREATED)
    end_str = end_date or datetime.now().strftime("%Y-%m-%d")
    start = datetime.strptime(start_str, "%Y-%m-%d")
    end = datetime.strptime(end_str, "%Y-%m-%d")
    if end < start:
        raise ValueError("end_date must be on or after start_date")

    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if end > today:
        raise ValueError(f"end_date ({end_str}) cannot be in the future")

    total_days = (end - start).days + 1
    if total_days > MAX_BACKFILL_DAYS:
        raise ValueError(f"Backfill range exceeds maximum of {MAX_BACKFILL_DAYS} days")

    delay = (
        0.0
        if active_adapter.name == "demo"
        else (REQUEST_DELAY if request_delay is None else request_delay)
    )

    logger.info(
        "Backfilling %d day(s) via %s: %s -> %s",
        total_days,
        active_adapter.display_name,
        start_str,
        end_str,
    )

    total_records = 0
    errors = 0
    days_processed = 0

    for i in range(total_days):
        date_str = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        try:
            points = active_adapter.get_historical_day(date_str)
            if points:
                count = store_historical_points(
                    points, adapter_name=active_adapter.name, site_id=info.site_id
                )
                total_records += count
                days_processed += 1
                logger.info("  %s: %d new records [%d/%d]", date_str, count, i + 1, total_days)
            else:
                logger.warning("  %s: no data returned", date_str)
        except UnsupportedOperationError:
            raise
        except Exception as exc:
            logger.error("  %s: ERROR %s", date_str, exc)
            errors += 1

        if delay > 0 and i + 1 < total_days:
            time.sleep(delay)

    summaries = compute_daily_summaries()
    return {
        "adapter": active_adapter.name,
        "site_id": info.site_id,
        "start_date": start_str,
        "end_date": end_str,
        "days_requested": total_days,
        "days_processed": days_processed,
        "records_stored": total_records,
        "errors": errors,
        "daily_summaries_count": summaries,
    }


def main() -> None:
    import argparse

    from solar_monitor import load_env

    load_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    parser = argparse.ArgumentParser(description="Backfill historical solar data")
    parser.add_argument(
        "--start", default=PLANT_CREATED, help=f"Start date (default: {PLANT_CREATED})"
    )
    parser.add_argument("--end", default=None, help="End date (default: today)")
    parser.add_argument("--adapter", default=None, help="Solar adapter name")
    args = parser.parse_args()
    backfill(args.start, args.end, adapter_name=args.adapter)


if __name__ == "__main__":
    main()
