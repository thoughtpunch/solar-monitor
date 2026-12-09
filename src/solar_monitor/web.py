#!/usr/bin/env python3
"""Local-first web dashboard and REST API server for Solar Monitor."""

from __future__ import annotations

import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any

from solar_monitor import get_data_dir, load_env
from solar_monitor.adapters import detect_adapter_name, get_adapter, list_adapters
from solar_monitor.advisor import advise_solar_surplus
from solar_monitor.analyze import get_analysis_report
from solar_monitor.database import (
    get_average_usage_by_hour,
    get_daily_summary,
    get_db_stats,
    get_peak_usage,
    get_recent_alerts,
    get_recent_readings,
    get_weather_history,
    init_db,
)
from solar_monitor.diagnostics import diagnose_system
from solar_monitor.irradiance import get_irradiance_forecast
from solar_monitor.models import PowerFlow
from solar_monitor.tou import plan_tou_schedule

logger = logging.getLogger(__name__)

WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.getenv("WEB_PORT", "8077"))
MAX_READINGS_HOURS = 720  # 30-day cap
MAX_READINGS_ROWS = 5000

DEFAULT_ROBOTS_TXT = "User-agent: *\nDisallow: /\n"


def _resolve_widget_data_path() -> Path:
    explicit = os.getenv("SOLAR_WIDGET_DATA_PATH", "").strip()
    if explicit:
        return Path(explicit)
    return get_data_dir() / "widget_data.json"


def _read_static_asset(filename: str) -> bytes | None:
    """Read a bundled static asset from package resources, with repo-checkout fallback."""
    try:
        pkg_file = resources.files("solar_monitor.static").joinpath(filename)
        if pkg_file.is_file():
            return pkg_file.read_bytes()
    except Exception:
        pass

    repo_root = Path(__file__).resolve().parents[2]
    for candidate in (repo_root / "web" / filename, repo_root / filename):
        if candidate.is_file():
            return candidate.read_bytes()
    return None


class SolarAPIHandler(BaseHTTPRequestHandler):
    """Strict, localhost-first HTTP handler (does NOT expose CWD files on GET/HEAD)."""

    def do_HEAD(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
        elif path == "/robots.txt":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
        else:
            self.send_error(404)

    def do_GET(self) -> None:
        try:
            self._route_get()
        except Exception as exc:
            logger.error("Unhandled error serving %s: %s", self.path, exc)
            self.serve_json({"error": "Internal server error"}, status=500)

    def _route_get(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self.serve_dashboard()
        elif path == "/robots.txt":
            self.serve_robots_txt()
        elif path == "/api/current":
            self.serve_json(self._get_current())
        elif path == "/api/adapters":
            self.serve_json({"active_adapter": detect_adapter_name(), "adapters": list_adapters()})
        elif path == "/api/health":
            payload, status = self._get_health()
            self.serve_json(payload, status=status)
        elif path == "/api/readings":
            self.serve_json(get_recent_readings(24, limit=MAX_READINGS_ROWS))
        elif path.startswith("/api/readings/"):
            raw_hours = path.split("/")[-1]
            try:
                hours = int(raw_hours)
                if hours <= 0 or hours > MAX_READINGS_HOURS:
                    raise ValueError
            except ValueError:
                self.serve_json(
                    {
                        "error": (
                            f"Invalid hours parameter '{raw_hours}'; "
                            f"expected integer 1..{MAX_READINGS_HOURS}"
                        )
                    },
                    status=400,
                )
                return
            self.serve_json(get_recent_readings(hours, limit=MAX_READINGS_ROWS))
        elif path == "/api/hourly":
            self.serve_json(get_average_usage_by_hour())
        elif path == "/api/peak":
            self.serve_json(get_peak_usage())
        elif path == "/api/summary":
            self.serve_json(get_daily_summary())
        elif path == "/api/weather":
            self.serve_json(get_weather_history(7))
        elif path == "/api/alerts":
            self.serve_json(get_recent_alerts(25))
        elif path == "/api/outages":
            self.serve_json(get_analysis_report())
        elif path == "/api/irradiance":
            self.serve_json(get_irradiance_forecast(hours=24).to_dict())
        elif path == "/api/surplus":
            cur = self._get_current()
            self.serve_json(
                advise_solar_surplus(
                    soc=float(cur.get("soc") or 0.0),
                    pv_power_w=float(cur.get("pv_power") or 0.0),
                    load_power_w=float(cur.get("load_power") or 0.0),
                    irradiance=get_irradiance_forecast(hours=24),
                )
            )
        elif path == "/api/tou":
            cur = self._get_current()
            self.serve_json(
                plan_tou_schedule(
                    current_soc=float(cur.get("soc") or 50.0),
                    irradiance=get_irradiance_forecast(hours=24),
                )
            )
        elif path == "/api/diagnostics":
            cur = self._get_current()
            adapter = get_adapter()
            info = adapter.get_system_info()
            flow = PowerFlow(
                soc=float(cur.get("soc") or 0.0),
                pv_power=float(cur.get("pv_power") or 0.0),
                load_power=float(cur.get("load_power") or 0.0),
                battery_power=float(cur.get("battery_power") or 0.0),
                grid_power=float(cur.get("grid_power") or 0.0),
                is_charging=bool(cur.get("is_charging", False)),
                timestamp=str(cur.get("updated") or ""),
                adapter=info.adapter,
                site_id=info.site_id,
            )
            self.serve_json(
                diagnose_system(
                    flow=flow, info=info, irradiance=get_irradiance_forecast(hours=12)
                )
            )
        else:
            self.send_error(404)

    def _get_current(self) -> dict[str, Any]:
        widget_path = _resolve_widget_data_path()
        try:
            with open(widget_path) as f:
                return json.load(f)
        except FileNotFoundError:
            return {"error": "No data yet. Run `solar-monitor run` first."}
        except json.JSONDecodeError:
            return {"error": "Snapshot temporarily unavailable; retrying on next refresh."}

    def _get_health(self) -> tuple[dict[str, Any], int]:
        try:
            adapter_name = detect_adapter_name()
            db_stats = get_db_stats()
            return (
                {
                    "status": "ok",
                    "adapter": adapter_name,
                    "database": db_stats,
                },
                200,
            )
        except Exception as exc:
            return ({"status": "degraded", "error": str(exc)}, 503)

    def serve_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def serve_robots_txt(self) -> None:
        body = _read_static_asset("robots.txt") or DEFAULT_ROBOTS_TXT.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def serve_dashboard(self) -> None:
        body = _read_static_asset("index.html")
        if body is None:
            self.send_error(404, "Dashboard asset not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("%s - %s", self.address_string(), format % args)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def main(port: int | None = None, host: str | None = None) -> None:
    load_env()
    init_db()
    bind_host = host or os.getenv("WEB_HOST", WEB_HOST)
    bind_port = port or int(os.getenv("WEB_PORT", str(WEB_PORT)))
    server = ReusableThreadingHTTPServer((bind_host, bind_port), SolarAPIHandler)
    print(f"Solar Monitor dashboard: http://{bind_host}:{bind_port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
