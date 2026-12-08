"""SolarEdge Monitoring Cloud API adapter.

Supports SolarEdge inverters and Energy Bank / StorEdge batteries via
https://monitoringapi.solaredge.com. Note: SolarEdge v1 Cloud API enforces a
300 requests/day per-site quota; set CHECK_INTERVAL >= 600s for 24/7 polling.
"""

from __future__ import annotations

import logging
from typing import Any

import requests

from solar_monitor.adapters.base import (
    AuthenticationError,
    BaseSolarAdapter,
    SolarAdapterError,
    redact_secrets,
)
from solar_monitor.models import (
    AdapterCapabilities,
    AdapterConfigField,
    EnergyStats,
    HistoricalPoint,
    PowerFlow,
    SystemInfo,
)

logger = logging.getLogger(__name__)

SOLAREDGE_API_BASE = "https://monitoringapi.solaredge.com"


class SolarEdgeAdapter(BaseSolarAdapter):
    """Adapter for SolarEdge Home inverters and Energy Bank batteries."""

    name = "solaredge"
    display_name = "SolarEdge (Monitoring API)"
    manufacturer = "SolarEdge Technologies"
    description = (
        "Real-time power flow, overview totals, and 15-minute historical "
        "PV/consumption/grid telemetry via the SolarEdge Monitoring API."
    )
    docs_url = "https://knowledge-center.solaredge.com/sites/kc/files/se_monitoring_api.pdf"
    capabilities = AdapterCapabilities(
        realtime_flow=True,
        energy_stats=True,
        historical_backfill=True,
        local_api=False,
        cloud_api=True,
        set_backup_reserve=False,
        set_operation_mode=False,
        grid_charge_control=False,
        multi_site=True,
    )
    config_fields = (
        AdapterConfigField(
            env_var="SOLAREDGE_API_KEY",
            description="SolarEdge Site API key (from Monitoring Portal Admin -> Site Access)",
            required=True,
            secret=True,
        ),
        AdapterConfigField(
            env_var="SOLAREDGE_SITE_ID",
            description="Numeric SolarEdge Site ID",
            required=True,
            example="1234567",
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.api_key: str = str(self._get_cfg("api_key", "SOLAREDGE_API_KEY", ""))
        self.site_id: str = str(self._get_cfg("site_id", "SOLAREDGE_SITE_ID", ""))
        self.api_base: str = str(
            self._get_cfg("api_base", "SOLAREDGE_API_BASE", SOLAREDGE_API_BASE)
        ).rstrip("/")
        self.timeout: float = float(
            self._get_cfg("timeout", "SOLAR_HTTP_TIMEOUT", 15.0)
        )
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    def authenticate(self) -> None:
        if not self.api_key or not self.site_id:
            raise AuthenticationError(
                "Missing SolarEdge configuration. Set SOLAREDGE_API_KEY and SOLAREDGE_SITE_ID."
            )
        self._authenticated = True
        logger.info("Configured SolarEdge Monitoring API for site %s", self.site_id)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._authenticated:
            self.authenticate()
        merged = dict(params or {})
        merged["api_key"] = self.api_key
        try:
            resp = self.session.get(
                f"{self.api_base}{path}", params=merged, timeout=self.timeout
            )
            if resp.status_code in (401, 403):
                raise AuthenticationError(
                    f"SolarEdge API authentication failed (HTTP {resp.status_code})"
                )
            resp.raise_for_status()
            return resp.json()
        except AuthenticationError:
            raise
        except requests.RequestException as exc:
            raise SolarAdapterError(
                f"SolarEdge API error: {redact_secrets(str(exc))}"
            ) from exc

    def get_power_flow(self) -> PowerFlow:
        payload = self._get(f"/site/{self.site_id}/currentPowerFlow.json")
        flow = payload.get("siteCurrentPowerFlow") or {}

        unit = str(flow.get("unit", "kW")).lower()
        mult = 1000.0 if unit == "kw" else 1.0

        pv_power = float((flow.get("PV") or {}).get("currentPower") or 0.0) * mult
        load_power = float((flow.get("LOAD") or {}).get("currentPower") or 0.0) * mult
        grid_raw = float((flow.get("GRID") or {}).get("currentPower") or 0.0) * mult

        connections = flow.get("connections") or []
        exporting = any(
            str(c.get("to", "")).upper() == "GRID" for c in connections
        )
        grid_power = -abs(grid_raw) if exporting else abs(grid_raw)

        storage = flow.get("STORAGE") or {}
        soc = float(storage.get("chargeLevel") or 0.0)
        battery_power = abs(float(storage.get("currentPower") or 0.0)) * mult
        storage_status = str(storage.get("status", "")).lower()
        is_charging = storage_status == "charging" or any(
            str(c.get("to", "")).upper() == "STORAGE" for c in connections
        )

        grid_status = str((flow.get("GRID") or {}).get("status", "Active")).lower()
        grid_connected = grid_status != "disabled"

        return PowerFlow(
            soc=soc,
            pv_power=max(0.0, pv_power),
            load_power=max(0.0, load_power),
            battery_power=battery_power,
            grid_power=grid_power,
            is_charging=is_charging,
            grid_connected=grid_connected,
            adapter=self.name,
            site_id=self.site_id,
            raw=flow,
        )

    def get_energy_stats(self) -> EnergyStats:
        payload = self._get(f"/site/{self.site_id}/overview.json")
        ov = payload.get("overview") or {}
        return EnergyStats(
            etoday=round(float((ov.get("lastDayData") or {}).get("energy") or 0.0) / 1000.0, 3),
            emonth=round(float((ov.get("lastMonthData") or {}).get("energy") or 0.0) / 1000.0, 3),
            eyear=round(float((ov.get("lastYearData") or {}).get("energy") or 0.0) / 1000.0, 3),
            etotal=round(float((ov.get("lifeTimeData") or {}).get("energy") or 0.0) / 1000.0, 3),
        )

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=self.site_id or "solaredge",
            site_name=str(
                self._get_cfg("site_name", "SOLAR_SITE_NAME", f"SolarEdge Site {self.site_id}")
            ),
            inverter_model="SolarEdge Home Hub / HD-Wave",
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            connection_mode="cloud",
            capabilities=self.get_capabilities(),
        )

    def get_historical_day(self, date_str: str) -> list[HistoricalPoint]:
        payload = self._get(
            f"/site/{self.site_id}/powerDetails.json",
            params={
                "startTime": f"{date_str} 00:00:00",
                "endTime": f"{date_str} 23:59:59",
            },
        )
        pd = payload.get("powerDetails") or {}
        unit = str(pd.get("unit", "W")).lower()
        mult = 1000.0 if unit == "kw" else 1.0
        meters = pd.get("meters") or []
        by_ts: dict[str, dict[str, float]] = {}
        for meter in meters:
            mtype = str(meter.get("type", "")).lower()
            for entry in meter.get("values") or []:
                ts_raw = entry.get("date")
                val = entry.get("value")
                if not ts_raw or val is None:
                    continue
                ts = str(ts_raw).replace(" ", "T")
                bucket = by_ts.setdefault(ts, {})
                bucket[mtype] = float(val) * mult

        points: list[HistoricalPoint] = []
        for ts in sorted(by_ts.keys()):
            b = by_ts[ts]
            pv_w = max(0.0, b.get("production", 0.0))
            load_w = max(0.0, b.get("consumption", 0.0))
            purchased = b.get("purchased", 0.0)
            feed_in = b.get("feedin", 0.0)
            grid_w = purchased - feed_in
            points.append(
                HistoricalPoint(
                    timestamp=ts,
                    soc=None,
                    pv_power=pv_w,
                    load_power=load_w,
                    battery_power=0.0,
                    grid_power=grid_w,
                    is_charging=False,
                )
            )
        return points
