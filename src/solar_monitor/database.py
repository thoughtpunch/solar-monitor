"""SQLite database for storing universal solar telemetry, forecasts, weather, and alerts."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from solar_monitor import get_data_dir

# Normalized SQL expression converting ISO '2026-05-01T12:00:00' to '2026-05-01 12:00:00'
# so string comparisons match SQLite datetime('now', 'localtime', ...) reliably.
_TS_NORM = "replace(substr(timestamp, 1, 19), 'T', ' ')"


def _resolve_db_path() -> str:
    explicit = os.getenv("SOLAR_DB_PATH", "").strip()
    if explicit:
        return explicit
    return str(get_data_dir() / "solar_monitor.db")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(_resolve_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def get_db():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Create tables and indexes if they don't exist, migrating legacy schemas safely."""
    with get_db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                soc REAL,
                pv_power REAL,
                load_power REAL,
                battery_power REAL,
                grid_power REAL,
                is_charging INTEGER,
                etoday REAL,
                emonth REAL,
                eyear REAL,
                etotal REAL,
                adapter TEXT DEFAULT 'solark',
                site_id TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS weather (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                temp REAL,
                humidity REAL,
                clouds REAL,
                description TEXT,
                wind_speed REAL,
                sunrise TEXT,
                sunset TEXT
            );

            CREATE TABLE IF NOT EXISTS forecasts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                current_soc REAL,
                drain_rate_w REAL,
                hours_until_empty REAL,
                hours_until_sunrise REAL,
                estimated_soc_at_sunrise REAL,
                will_deplete INTEGER,
                cloud_cover REAL
            );

            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                message TEXT,
                alert_type TEXT
            );

            CREATE TABLE IF NOT EXISTS daily_summary (
                date TEXT PRIMARY KEY,
                pv_kwh REAL,
                load_kwh REAL,
                battery_charge_kwh REAL,
                grid_kwh REAL,
                min_soc REAL,
                max_soc REAL,
                avg_load_w REAL,
                peak_load_w REAL,
                peak_pv_w REAL
            );

            CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings(timestamp);
            CREATE INDEX IF NOT EXISTS idx_weather_ts ON weather(timestamp);
            CREATE INDEX IF NOT EXISTS idx_forecasts_ts ON forecasts(timestamp);
            CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(timestamp);
        """)
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(readings)").fetchall()
        }
        if "adapter" not in cols:
            try:
                conn.execute(
                    "ALTER TABLE readings ADD COLUMN adapter TEXT DEFAULT 'solark'"
                )
            except sqlite3.OperationalError:
                pass
        if "site_id" not in cols:
            try:
                conn.execute(
                    "ALTER TABLE readings ADD COLUMN site_id TEXT DEFAULT ''"
                )
            except sqlite3.OperationalError:
                pass


def store_reading(
    soc: float | None,
    pv_power: float,
    load_power: float,
    battery_power: float,
    grid_power: float,
    is_charging: bool,
    etoday: float = 0,
    emonth: float = 0,
    eyear: float = 0,
    etotal: float = 0,
    adapter: str = "solark",
    timestamp: str | None = None,
    site_id: str = "",
) -> None:
    with get_db() as conn:
        conn.execute(
            """INSERT INTO readings
               (timestamp, soc, pv_power, load_power, battery_power, grid_power,
                is_charging, etoday, emonth, eyear, etotal, adapter, site_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                timestamp or datetime.now().isoformat(timespec="seconds"),
                soc,
                pv_power,
                load_power,
                battery_power,
                grid_power,
                int(is_charging),
                etoday,
                emonth,
                eyear,
                etotal,
                adapter,
                site_id,
            ),
        )


def store_weather(
    temp: float,
    humidity: float,
    clouds: float,
    description: str,
    wind_speed: float,
    sunrise: str,
    sunset: str,
) -> None:
    with get_db() as conn:
        conn.execute(
            """INSERT INTO weather
               (timestamp, temp, humidity, clouds, description, wind_speed, sunrise, sunset)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                datetime.now().isoformat(timespec="seconds"),
                temp,
                humidity,
                clouds,
                description,
                wind_speed,
                sunrise,
                sunset,
            ),
        )


def store_forecast(forecast: Any, cloud_cover: float = 0) -> None:
    with get_db() as conn:
        conn.execute(
            """INSERT INTO forecasts
               (timestamp, current_soc, drain_rate_w, hours_until_empty,
                hours_until_sunrise, estimated_soc_at_sunrise, will_deplete, cloud_cover)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                datetime.now().isoformat(timespec="seconds"),
                forecast.current_soc,
                forecast.drain_rate_w,
                forecast.hours_until_empty,
                forecast.hours_until_sunrise,
                forecast.estimated_soc_at_sunrise,
                int(forecast.will_deplete),
                cloud_cover,
            ),
        )


def store_alert(message: str, alert_type: str = "battery_low") -> None:
    with get_db() as conn:
        conn.execute(
            "INSERT INTO alerts (timestamp, message, alert_type) VALUES (?, ?, ?)",
            (datetime.now().isoformat(timespec="seconds"), message, alert_type),
        )


def get_recent_alerts(limit: int = 25) -> list[dict[str, Any]]:
    """Return the most recent stored alerts."""
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT * FROM alerts ORDER BY {_TS_NORM} DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_recent_readings(
    hours: int = 24,
    limit: int | None = None,
    adapter: str | None = None,
) -> list[dict[str, Any]]:
    """Get readings from the last N hours (bounded to <= now)."""
    clauses = [
        f"{_TS_NORM} > datetime('now', 'localtime', ?)",
        f"{_TS_NORM} <= datetime('now', 'localtime', '+5 minutes')",
    ]
    params: list[Any] = [f"-{hours} hours"]
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)
    sql = f"SELECT * FROM readings WHERE {' AND '.join(clauses)} ORDER BY {_TS_NORM} DESC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def get_average_load(hours: int = 24, adapter: str | None = None) -> float:
    """Get average load over the last N hours."""
    clauses = [
        f"{_TS_NORM} > datetime('now', 'localtime', ?)",
        f"{_TS_NORM} <= datetime('now', 'localtime', '+5 minutes')",
        "load_power IS NOT NULL AND load_power >= 0",
    ]
    params: list[Any] = [f"-{hours} hours"]
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)
    with get_db() as conn:
        row = conn.execute(
            f"SELECT AVG(load_power) as avg_load FROM readings WHERE {' AND '.join(clauses)}",
            params,
        ).fetchone()
        return float(row["avg_load"]) if row and row["avg_load"] is not None else 0.0


def get_average_nighttime_load(adapter: str | None = None) -> float:
    """Get average load during nighttime hours (6pm-6am) over past 7 days."""
    clauses = [
        f"{_TS_NORM} > datetime('now', 'localtime', '-7 days')",
        f"{_TS_NORM} <= datetime('now', 'localtime', '+5 minutes')",
        "(CAST(strftime('%H', timestamp) AS INTEGER) >= 18 "
        "OR CAST(strftime('%H', timestamp) AS INTEGER) < 6)",
        "load_power > 0",
    ]
    params: list[Any] = []
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)
    with get_db() as conn:
        row = conn.execute(
            f"SELECT AVG(load_power) as avg_load FROM readings WHERE {' AND '.join(clauses)}",
            params,
        ).fetchone()
        return float(row["avg_load"]) if row and row["avg_load"] is not None else 0.0


def get_average_usage_by_hour(
    days: int = 7, adapter: str | None = None
) -> list[dict[str, Any]]:
    """Get average load per hour of day over the last N days."""
    clauses = [
        f"{_TS_NORM} > datetime('now', 'localtime', ?)",
        f"{_TS_NORM} <= datetime('now', 'localtime', '+5 minutes')",
        "load_power > 0",
    ]
    params: list[Any] = [f"-{days} days"]
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT
                CAST(strftime('%H', timestamp) AS INTEGER) as hour,
                AVG(load_power) as avg_load,
                MAX(load_power) as peak_load,
                COUNT(*) as samples
               FROM readings
               WHERE {' AND '.join(clauses)}
               GROUP BY hour
               ORDER BY hour""",
            params,
        ).fetchall()
        return [dict(r) for r in rows]


def get_hourly_load_profile(
    days: int = 30, adapter: str | None = None
) -> dict[int, float]:
    """Get average load per hour-of-day for overnight hours (5pm-9am)."""
    clauses = [
        f"{_TS_NORM} > datetime('now', 'localtime', ?)",
        f"{_TS_NORM} <= datetime('now', 'localtime', '+5 minutes')",
        "load_power > 0",
        "(CAST(strftime('%H', timestamp) AS INTEGER) >= 17 "
        "OR CAST(strftime('%H', timestamp) AS INTEGER) < 9)",
    ]
    params: list[Any] = [f"-{days} days"]
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT
                CAST(strftime('%H', timestamp) AS INTEGER) as hour,
                AVG(load_power) as avg_load,
                COUNT(*) as samples
               FROM readings
               WHERE {' AND '.join(clauses)}
               GROUP BY hour
               ORDER BY hour""",
            params,
        ).fetchall()
        return {int(row["hour"]): float(row["avg_load"]) for row in rows}


def get_peak_usage(days: int = 7, adapter: str | None = None) -> dict[str, Any]:
    """Get peak usage stats over the last N days."""
    clauses = [
        f"{_TS_NORM} > datetime('now', 'localtime', ?)",
        f"{_TS_NORM} <= datetime('now', 'localtime', '+5 minutes')",
        "load_power > 0",
    ]
    params: list[Any] = [f"-{days} days"]
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)
    with get_db() as conn:
        row = conn.execute(
            f"""SELECT
                MAX(load_power) as peak_load_w,
                timestamp as peak_time,
                AVG(load_power) as avg_load_w
               FROM readings
               WHERE {' AND '.join(clauses)}""",
            params,
        ).fetchone()
        return dict(row) if row else {}


def get_hours_left_at_current_usage(
    soc: float,
    load_power_w: float,
    battery_capacity_wh: float = 15000,
    min_soc: float = 20.0,
) -> float:
    """Calculate hours of battery left at the current load."""
    usable_soc = max(0.0, soc - min_soc)
    usable_wh = (usable_soc / 100.0) * battery_capacity_wh
    if load_power_w <= 0:
        return float("inf")
    return usable_wh / load_power_w


def get_daily_summary(
    date: str | None = None, adapter: str | None = None
) -> dict[str, Any]:
    """Get a summary of a given day's readings (using computed kWh if etoday is 0)."""
    if date is None:
        date = datetime.now().strftime("%Y-%m-%d")
    clauses = ["date(timestamp) = ?"]
    params: list[Any] = [date]
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)
    with get_db() as conn:
        row = conn.execute(
            f"""SELECT
                MIN(soc) as min_soc,
                MAX(soc) as max_soc,
                AVG(load_power) as avg_load,
                MAX(load_power) as peak_load,
                AVG(pv_power) as avg_pv,
                MAX(pv_power) as peak_pv,
                MAX(etoday) as total_generation,
                COUNT(*) as readings_count
               FROM readings
               WHERE {' AND '.join(clauses)}""",
            params,
        ).fetchone()
        result = dict(row) if row else {}
        result["date"] = date

        # Fall back to integrated daily_summary pv_kwh if readings came from backfill
        if (result.get("total_generation") or 0) == 0:
            ds = conn.execute(
                "SELECT pv_kwh, load_kwh FROM daily_summary WHERE date = ?", (date,)
            ).fetchone()
            if ds and ds["pv_kwh"] is not None:
                result["total_generation"] = round(float(ds["pv_kwh"]), 3)
                result["load_kwh"] = round(float(ds["load_kwh"] or 0.0), 3)
        return result


def get_daily_summaries(
    days: int = 7, adapter: str | None = None
) -> list[dict[str, Any]]:
    """Get aggregated daily summaries for the last N days."""
    clauses = [
        f"{_TS_NORM} > datetime('now', 'localtime', ?)",
        f"{_TS_NORM} <= datetime('now', 'localtime', '+5 minutes')",
    ]
    params: list[Any] = [f"-{days} days"]
    if adapter:
        clauses.append("adapter = ?")
        params.append(adapter)
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT
                date(r.timestamp) as date,
                MIN(r.soc) as min_soc,
                MAX(r.soc) as max_soc,
                AVG(r.load_power) as avg_load_w,
                MAX(r.load_power) as peak_load_w,
                MAX(r.pv_power) as peak_pv_w,
                CASE
                    WHEN COALESCE(MAX(r.etoday), 0) > 0 THEN MAX(r.etoday)
                    ELSE COALESCE(d.pv_kwh, 0)
                END as total_generation_kwh,
                COUNT(*) as readings_count
               FROM readings r
               LEFT JOIN daily_summary d ON d.date = date(r.timestamp)
               WHERE {' AND '.join(clauses)}
               GROUP BY date(r.timestamp)
               ORDER BY date DESC""",
            params,
        ).fetchall()
        return [dict(r) for r in rows]


def get_weather_history(days: int = 7) -> list[dict[str, Any]]:
    """Get weather data from the last N days."""
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT * FROM weather
               WHERE {_TS_NORM} > datetime('now', 'localtime', ?)
               ORDER BY {_TS_NORM} DESC""",
            (f"-{days} days",),
        ).fetchall()
        return [dict(r) for r in rows]


def get_db_stats() -> dict[str, Any]:
    """Return high-level database health and row counts (without exposing host paths)."""
    with get_db() as conn:
        readings = conn.execute(
            "SELECT COUNT(*) as cnt, MIN(timestamp) as first_ts, MAX(timestamp) as last_ts FROM readings"
        ).fetchone()
        alerts_cnt = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
        weather_cnt = conn.execute("SELECT COUNT(*) FROM weather").fetchone()[0]
        forecasts_cnt = conn.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0]
        return {
            "readings_count": readings["cnt"],
            "first_reading": readings["first_ts"],
            "last_reading": readings["last_ts"],
            "alerts_count": alerts_cnt,
            "weather_count": weather_cnt,
            "forecasts_count": forecasts_cnt,
        }
