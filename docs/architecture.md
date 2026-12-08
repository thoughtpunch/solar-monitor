# System Architecture

## Overview

Solar Monitor separates hardware-specific communication from analytics, forecasting, alerting, and AI agent interfaces through a normalized adapter layer.

```mermaid
flowchart TD
    A[Solar Hardware / Cloud APIs] --> B[BaseSolarAdapter]
    B --> C[Normalized Models<br/>PowerFlow · EnergyStats · SystemInfo · HistoricalPoint]
    C --> D[(SQLite WAL Database)]
    C --> E[Hourly-Profile Forecast & Scenario Engine]
    W[OpenWeatherMap API] --> E
    D --> E
    E --> F[Multi-Channel Alert Engine]
    C --> G[MCP Server<br/>16 Tools · 5 Resources · 4 Prompts]
    D --> G
    E --> G
    D --> H[Local Web Dashboard & REST API]
    C --> I[Unified CLI & macOS Widget]
```

## Normalized Sign Conventions

Every adapter converts vendor-specific telemetry into a single canonical convention:

| Field | Units | Sign Convention |
|-------|-------|-----------------|
| `soc` | `%` | `0.0` to `100.0` |
| `pv_power` | `W` | Always `>= 0` |
| `load_power` | `W` | Always `>= 0` |
| `battery_power` | `W` | Magnitude `>= 0` (`is_charging=True` when charging, `False` when discharging) |
| `grid_power` | `W` | Positive = importing from grid, Negative = exporting to grid |

## Forecasting Algorithm

Instead of naive flat-rate drain projection, `forecast.py` integrates energy consumption **hour-by-hour** from the current time (or sunset) until usable morning solar:

1. **Usable Solar Hour:** Interpolated between `08:00` (0% clouds) and `10:00` (100% clouds) using OpenWeatherMap's daylight cloud forecast, clamped to never precede sunrise.
2. **Post-Midnight Awareness:** Between midnight and morning usable solar, `forecast_overnight` models the *remaining current night* through today's morning solar; after morning solar, it models tonight's sunset through tomorrow morning.
3. **Hourly Load Profile:** Loads the past 30 days of overnight hourly load averages (`17:00`–`08:00`) from SQLite, falling back to a generic residential curve when fewer than 8 hourly buckets exist.
4. **Risk Tiers (Cutoff-Relative):**
   - `critical`: Projected SOC `< safety_cutoff` (always takes precedence, regardless of cutoff value)
   - `warning`: `safety_cutoff` up to `max(safety_cutoff + 15%, 35%)` *(overnight)* or `max(safety_cutoff + 10%, 35%)` *(realtime)*
   - `watch`: Below `max(safety_cutoff + 30%, 50%)`
   - `ok`: `>= max(safety_cutoff + 30%, 50%)`

## SQLite Schema

Five tables in WAL mode (stored in `SOLAR_DATA_DIR`, repo root when running from source, or `~/.local/share/solar-monitor` when installed from a wheel):

- `readings` — timestamped SOC, PV/load/battery/grid watts, charging flag, cumulative kWh, `adapter`, and `site_id` (deduplicated per `(timestamp, adapter)`)
- `weather` — temperature, humidity, cloud %, description, wind speed, sunrise/sunset ISO timestamps
- `forecasts` — logged depletion predictions for accuracy auditing
- `alerts` — persisted alert log with timestamps and types
- `daily_summary` — cadence-agnostic integrated daily kWh, min/max SOC, and peak stats

## Local REST API (`solar-monitor web`)

Binds to `127.0.0.1:8077` by default (configurable via `WEB_HOST` and `WEB_PORT`) using a threaded HTTP server without wildcard CORS or CWD file exposure:

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | `GET`, `HEAD` | Vue 3 + Chart.js dashboard |
| `/robots.txt` | `GET`, `HEAD` | Crawler policy (`Disallow: /`) |
| `/api/current` | `GET` | Atomic JSON snapshot of latest telemetry, forecast, and weather |
| `/api/adapters` | `GET` | Registered adapter catalog, schemas, and active adapter |
| `/api/health` | `GET` | Active adapter & SQLite database health (HTTP 200 or 503) |
| `/api/readings` | `GET` | Last 24h of readings (capped at 5,000 rows) |
| `/api/readings/{hours}` | `GET` | Last N hours (`1..720`; returns HTTP 400 if out of range) |
| `/api/hourly` | `GET` | 7-day average & peak load by hour of day |
| `/api/peak` | `GET` | 7-day peak and average demand |
| `/api/summary` | `GET` | Today's summary stats (falling back to integrated backfill kWh) |
| `/api/weather` | `GET` | 7-day weather history |
| `/api/alerts` | `GET` | Recent 25 alerts |
| `/api/outages` | `GET` | Historical outage analysis & recommended evening threshold |
