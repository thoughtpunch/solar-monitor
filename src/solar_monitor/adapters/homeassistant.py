"""Home Assistant REST API bridge adapter — unlocks 50+ solar/battery brands locally.

Reads live solar, battery, load, and grid sensor states directly from a local
Home Assistant instance via `/api/states/{entity_id}` and supports historical
day backfill via `/api/history/period/{start}`.
"""

from __future__ import annotations

import logging
from datetime import datetime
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


def _parse_numeric_state(payload: dict[str, Any], target_unit: str = "W") -> float:
    raw = str(payload.get("state", "")).strip().lower()
    if raw in ("", "unknown", "unavailable", "none"):
        return 0.0
    val = float(raw)
    unit = str((payload.get("attributes") or {}).get("unit_of_measurement", "")).strip()
    if target_unit == "W" and unit.lower() == "kw":
        return val * 1000.0
    if target_unit == "kWh" and unit.lower() == "wh":
        return val / 1000.0
    return val


class HomeAssistantAdapter(BaseSolarAdapter):
    """Bridge adapter reading solar & battery entities from Home Assistant."""

    name = "homeassistant"
    display_name = "Home Assistant (Local REST API Bridge)"
    manufacturer = "Universal via Home Assistant (50+ inverter integrations)"
    description = (
        "Reads live solar, battery, load, and grid sensor entities from any "
        "Home Assistant instance with historical period backfill."
    )
    docs_url = "https://developers.home-assistant.io/docs/api/rest/"
    capabilities = AdapterCapabilities(
        realtime_flow=True,
        energy_stats=True,
        historical_backfill=True,
        local_api=True,
        cloud_api=False,
        set_backup_reserve=False,
        set_operation_mode=False,
        grid_charge_control=False,
        multi_site=False,
    )
    config_fields = (
        AdapterConfigField(
            env_var="HA_URL",
            description="Home Assistant base URL (e.g. http://homeassistant.local:8123)",
            required=True,
            example="http://homeassistant.local:8123",
        ),
        AdapterConfigField(
            env_var="HA_TOKEN",
            description="Home Assistant Long-Lived Access Token",
            required=True,
            secret=True,
        ),
        AdapterConfigField(
            env_var="HA_SOC_ENTITY",
            description="Battery SOC % entity ID",
            required=False,
            default="sensor.solar_battery_soc",
        ),
        AdapterConfigField(
            env_var="HA_PV_ENTITY",
            description="Solar PV power entity ID (W or kW)",
            required=False,
            default="sensor.solar_pv_power",
        ),
        AdapterConfigField(
            env_var="HA_LOAD_ENTITY",
            description="Home load power entity ID (W or kW)",
            required=False,
            default="sensor.solar_load_power",
        ),
        AdapterConfigField(
            env_var="HA_BATTERY_POWER_ENTITY",
            description="Battery power entity ID (W or kW; positive=charging by default, set HA_BATTERY_INVERT=1 if positive=discharging)",
            required=False,
            default="sensor.solar_battery_power",
        ),
        AdapterConfigField(
            env_var="HA_GRID_ENTITY",
            description="Grid power entity ID (W or kW; positive=import, negative=export)",
            required=False,
            default="sensor.solar_grid_power",
        ),
        AdapterConfigField(
            env_var="HA_TODAY_ENERGY_ENTITY",
            description="Daily PV energy generation entity ID (kWh or Wh)",
            required=False,
            default="sensor.solar_energy_today",
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.url: str = str(self._get_cfg("url", "HA_URL", "")).strip().rstrip("/")
        self.token: str = str(self._get_cfg("token", "HA_TOKEN", "")).strip()
        self.soc_entity: str = str(
            self._get_cfg("soc_entity", "HA_SOC_ENTITY", "sensor.solar_battery_soc")
        )
        self.pv_entity: str = str(
            self._get_cfg("pv_entity", "HA_PV_ENTITY", "sensor.solar_pv_power")
        )
        self.load_entity: str = str(
            self._get_cfg("load_entity", "HA_LOAD_ENTITY", "sensor.solar_load_power")
        )
        self.battery_power_entity: str = str(
            self._get_cfg(
                "battery_power_entity",
                "HA_BATTERY_POWER_ENTITY",
                "sensor.solar_battery_power",
            )
        )
        self.grid_entity: str = str(
            self._get_cfg("grid_entity", "HA_GRID_ENTITY", "sensor.solar_grid_power")
        )
        self.today_energy_entity: str = str(
            self._get_cfg(
                "today_energy_entity",
                "HA_TODAY_ENERGY_ENTITY",
                "sensor.solar_energy_today",
            )
        )
        self.invert_battery_sign: bool = str(
            self._get_cfg("invert_battery_sign", "HA_BATTERY_INVERT", "false")
        ).lower() in ("1", "true", "yes")
        self.timeout: float = float(self._get_cfg("timeout", "SOLAR_HTTP_TIMEOUT", 10.0))
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    def authenticate(self) -> None:
        if not self.url or not self.token:
            raise AuthenticationError(
                "Missing Home Assistant configuration. Set HA_URL and HA_TOKEN."
            )
        self.session.headers["Authorization"] = f"Bearer {self.token}"
        self._authenticated = True

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if not self._authenticated:
            self.authenticate()
        try:
            resp = self.session.get(
                f"{self.url}{path}", params=params, timeout=self.timeout
            )
            if resp.status_code in (401, 403):
                raise AuthenticationError(
                    f"Home Assistant authentication failed (HTTP {resp.status_code})"
                )
            resp.raise_for_status()
            return resp.json()
        except AuthenticationError:
            raise
        except requests.RequestException as exc:
            raise SolarAdapterError(
                f"Home Assistant API error: {redact_secrets(str(exc))}"
            ) from exc

    def _read_entity(self, entity_id: str, unit: str = "W") -> float:
        if not entity_id:
            return 0.0
        payload = self._get(f"/api/states/{entity_id}")
        return _parse_numeric_state(payload, target_unit=unit)

    def get_power_flow(self) -> PowerFlow:
        soc = max(0.0, min(100.0, self._read_entity(self.soc_entity, unit="%")))
        pv_w = max(0.0, self._read_entity(self.pv_entity, unit="W"))
        load_w = max(0.0, self._read_entity(self.load_entity, unit="W"))
        batt_raw = self._read_entity(self.battery_power_entity, unit="W")
        grid_w = self._read_entity(self.grid_entity, unit="W")

        is_charging = batt_raw < 0 if self.invert_battery_sign else batt_raw > 0
        return PowerFlow(
            soc=round(soc, 1),
            pv_power=round(pv_w, 1),
            load_power=round(load_w, 1),
            battery_power=round(abs(batt_raw), 1),
            grid_power=round(grid_w, 1),
            is_charging=is_charging,
            grid_connected=True,
            adapter=self.name,
            site_id=self.url,
        )

    def get_energy_stats(self) -> EnergyStats:
        etoday = max(0.0, self._read_entity(self.today_energy_entity, unit="kWh"))
        return EnergyStats(etoday=round(etoday, 3))

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=self.url or "homeassistant",
            site_name=str(
                self._get_cfg("site_name", "SOLAR_SITE_NAME", "Home Assistant Solar")
            ),
            inverter_model="Home Assistant Energy Bridge",
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            connection_mode="local",
            capabilities=self.get_capabilities(),
        )

    def get_historical_day(self, date_str: str) -> list[HistoricalPoint]:
        entities = [
            e
            for e in (self.soc_entity, self.pv_entity, self.load_entity, self.grid_entity)
            if e
        ]
        if not entities:
            return []

        hist = self._get(
            f"/api/history/period/{date_str}T00:00:00",
            params={
                "end_time": f"{date_str}T23:59:59",
                "filter_entity_id": ",".join(entities),
                "minimal_response": "1",
            },
        )
        # Bucket changes by 5-minute floor timestamp
        buckets: dict[str, dict[str, float]] = {}
        for series in hist or []:
            if not series:
                continue
            eid = series[0].get("entity_id", "")
            for entry in series:
                raw_ts = str(entry.get("last_changed") or entry.get("last_updated") or "")
                if not raw_ts:
                    continue
                try:
                    dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    floored = dt.replace(
                        minute=(dt.minute // 5) * 5, second=0, microsecond=0, tzinfo=None
                    )
                    key = floored.isoformat(timespec="seconds")
                except ValueError:
                    continue
                val = _parse_numeric_state(entry, target_unit="%" if eid == self.soc_entity else "W")
                b = buckets.setdefault(key, {})
                if eid == self.soc_entity:
                    b["soc"] = val
                elif eid == self.pv_entity:
                    b["pv"] = max(0.0, val)
                elif eid == self.load_entity:
                    b["load"] = max(0.0, val)
                elif eid == self.grid_entity:
                    b["grid"] = val

        points: list[HistoricalPoint] = []
        for ts in sorted(buckets.keys()):
            b = buckets[ts]
            pv_w = b.get("pv", 0.0)
            load_w = b.get("load", 0.0)
            grid_w = b.get("grid", 0.0)
            net_batt = pv_w - load_w + grid_w
            points.append(
                HistoricalPoint(
                    timestamp=ts,
                    soc=b.get("soc"),
                    pv_power=pv_w,
                    load_power=load_w,
                    battery_power=abs(net_batt),
                    grid_power=grid_w,
                    is_charging=net_batt > 0,
                )
            )
        return points
