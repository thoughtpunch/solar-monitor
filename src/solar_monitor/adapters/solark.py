"""Sol-Ark solar monitoring adapter (MySolArk Cloud API).

Communicates with the SolArk Cloud API (https://api.solarkcloud.com) using
OAuth2 password grant authentication with automatic token refresh. Supports
Sol-Ark (and Deye/Sunsynk units registered on MySolArk Cloud).
"""

from __future__ import annotations

import logging
import time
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
    ControlActionResult,
    EnergyStats,
    HistoricalPoint,
    InverterMode,
    PowerFlow,
    SystemInfo,
)

logger = logging.getLogger(__name__)

SOLARK_API_BASE = "https://api.solarkcloud.com"

# Explicit full flag sets so switching modes clears prior flags cleanly.
# OFF_GRID is intentionally omitted because cloud APIs cannot safely toggle AC isolation relays.
_MODE_MAP: dict[InverterMode, dict[str, str]] = {
    InverterMode.SELF_CONSUMPTION: {
        "sysWorkMode": "2",
        "limit": "1",
        "peakAndVallery": "0",
        "sdChargeOn": "0",
    },
    InverterMode.BACKUP_ONLY: {
        "sysWorkMode": "1",
        "limit": "1",
        "peakAndVallery": "0",
        "sdChargeOn": "1",
    },
    InverterMode.TIME_OF_USE: {
        "sysWorkMode": "2",
        "limit": "1",
        "peakAndVallery": "1",
        "sdChargeOn": "0",
    },
    InverterMode.GRID_CHARGE: {
        "sysWorkMode": "1",
        "limit": "1",
        "peakAndVallery": "0",
        "sdChargeOn": "1",
    },
}


def _parse_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return bool(val)


def _first_float(data: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in data and data[key] is not None and data[key] != "":
            return float(data[key])
    return default


class SolArkAdapter(BaseSolarAdapter):
    """Adapter for Sol-Ark hybrid inverters via SolArk Cloud API."""

    name = "solark"
    display_name = "Sol-Ark (MySolArk Cloud)"
    manufacturer = "Sol-Ark"
    description = (
        "Real-time telemetry, 5-minute historical backfill, and opt-in inverter "
        "settings control via the MySolArk Cloud REST API."
    )
    docs_url = "https://www.mysolark.com"
    capabilities = AdapterCapabilities(
        realtime_flow=True,
        energy_stats=True,
        historical_backfill=True,
        local_api=False,
        cloud_api=True,
        set_backup_reserve=True,
        set_operation_mode=True,
        grid_charge_control=True,
        multi_site=True,
    )
    config_fields = (
        AdapterConfigField(
            env_var="SOLARK_USERNAME",
            description="MySolArk account email address",
            required=True,
            example="you@example.com",
        ),
        AdapterConfigField(
            env_var="SOLARK_PASSWORD",
            description="MySolArk account password",
            required=True,
            secret=True,
        ),
        AdapterConfigField(
            env_var="SOLARK_PLANT_ID",
            description="Plant ID from MySolArk URL (/plants/overview/{PLANT_ID})",
            required=True,
            example="123456",
        ),
        AdapterConfigField(
            env_var="SOLARK_INVERTER_SN",
            description="Optional inverter serial number (required for remote control writes)",
            required=False,
            example="2301012345",
        ),
        AdapterConfigField(
            env_var="SOLARK_API_BASE",
            description="Override API base URL (e.g. regional endpoint)",
            required=False,
            default=SOLARK_API_BASE,
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.username: str = str(self._get_cfg("username", "SOLARK_USERNAME", ""))
        self.password: str = str(self._get_cfg("password", "SOLARK_PASSWORD", ""))
        self.plant_id: str = str(self._get_cfg("plant_id", "SOLARK_PLANT_ID", "0"))
        self.inverter_sn: str = str(
            self._get_cfg("inverter_sn", "SOLARK_INVERTER_SN", "")
        )
        self.api_base: str = str(
            self._get_cfg("api_base", "SOLARK_API_BASE", SOLARK_API_BASE)
        ).rstrip("/")
        self.timeout: float = float(self._get_cfg("timeout", "SOLAR_HTTP_TIMEOUT", 15.0))
        self.session = requests.Session()
        self.session.headers.update(
            {
                "accept": "application/json",
                "origin": "https://www.mysolark.com",
                "referer": "https://www.mysolark.com/",
                "user-agent": "SolarMonitor/0.1 (Universal Home Solar MCP)",
            }
        )
        self._token_expires: float = 0.0
        self._last_set_reserve_pct: int | None = None
        self._last_set_mode: str | None = None

    def authenticate(self) -> None:
        if not self.username or not self.password:
            raise AuthenticationError(
                "Missing Sol-Ark credentials. Set SOLARK_USERNAME and SOLARK_PASSWORD."
            )
        try:
            resp = self.session.post(
                f"{self.api_base}/oauth/token",
                json={
                    "username": self.username,
                    "password": self.password,
                    "grant_type": "password",
                    "client_id": "csp-web",
                },
                timeout=self.timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        except requests.RequestException as exc:
            raise AuthenticationError(
                f"SolArk login HTTP error: {redact_secrets(str(exc))}"
            ) from exc

        if payload.get("code", 0) != 0:
            raise AuthenticationError(
                f"SolArk login rejected: {payload.get('msg', 'unknown error')}"
            )

        data = payload.get("data") or {}
        token = data.get("access_token")
        if not token:
            raise AuthenticationError("SolArk login response missing access_token")

        expires_in = float(data.get("expires_in", 3600))
        refresh_buffer = 60.0 if expires_in > 120.0 else expires_in * 0.2
        self.session.headers["authorization"] = f"Bearer {token}"
        self._token_expires = time.time() + max(1.0, expires_in - refresh_buffer)
        self._authenticated = True
        logger.info("Authenticated with SolArk Cloud API")

    def _ensure_auth(self) -> None:
        if not self._authenticated or time.time() >= self._token_expires:
            self.authenticate()

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        self._ensure_auth()
        url = f"{self.api_base}{path}"
        resp = self.session.request(
            method, url, params=params, json=json_body, timeout=self.timeout
        )
        if resp.status_code == 401 and retry_auth:
            logger.info("SolArk token expired (401), re-authenticating...")
            self._authenticated = False
            self.authenticate()
            return self._request_json(
                method, path, params=params, json_body=json_body, retry_auth=False
            )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("code", 0) != 0:
            msg = payload.get("msg", "API error")
            if ("401" in str(msg) or "Unauthorized" in str(msg)) and retry_auth:
                self._authenticated = False
                self.authenticate()
                return self._request_json(
                    method,
                    path,
                    params=params,
                    json_body=json_body,
                    retry_auth=False,
                )
            raise SolarAdapterError(f"SolArk API error on {path}: {msg}")
        return payload.get("data") or {}

    def get_power_flow(self) -> PowerFlow:
        data = self._request_json(
            "GET", f"/api/v1/plant/energy/{self.plant_id}/flow"
        )
        soc = _first_float(data, "soc")
        pv_power = _first_float(data, "pvPower", "pv_power")
        load_power = _first_float(data, "loadOrEpsPower", "loadPower", "load_power")
        raw_batt = _first_float(data, "battPower", "battery_power")
        grid_power = _first_float(data, "gridOrMeterPower", "gridPower", "grid_power")
        gen_power = _first_float(data, "genPower")

        if "toBat" in data and data["toBat"] is not None:
            is_charging = _parse_bool(data["toBat"])
        else:
            is_charging = raw_batt < 0

        grid_connected = _parse_bool(data.get("existsGrid"), default=True)
        if _parse_bool(data.get("toGrid"), default=False):
            grid_power = -abs(grid_power)

        return PowerFlow(
            soc=soc,
            pv_power=max(0.0, pv_power),
            load_power=max(0.0, load_power),
            battery_power=abs(raw_batt),
            grid_power=grid_power,
            is_charging=is_charging,
            grid_connected=grid_connected,
            generator_power=max(0.0, gen_power),
            adapter=self.name,
            site_id=self.plant_id,
            raw=data,
        )

    def get_energy_stats(self) -> EnergyStats:
        data = self._request_json("GET", f"/api/v1/plant/{self.plant_id}/realtime")
        return EnergyStats(
            etoday=_first_float(data, "etoday"),
            emonth=_first_float(data, "emonth"),
            eyear=_first_float(data, "eyear"),
            etotal=_first_float(data, "etotal"),
        )

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=self.plant_id,
            site_name=str(
                self._get_cfg("site_name", "SOLAR_SITE_NAME", f"Sol-Ark Plant {self.plant_id}")
            ),
            inverter_model=str(
                self._get_cfg("inverter_model", "SOLARK_INVERTER_MODEL", "Sol-Ark Hybrid")
            ),
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            backup_reserve_pct=self._last_set_reserve_pct,
            operation_mode=self._last_set_mode,
            connection_mode="cloud",
            capabilities=self.get_capabilities(),
        )

    def get_historical_day(self, date_str: str) -> list[HistoricalPoint]:
        data = self._request_json(
            "GET",
            f"/api/v1/plant/energy/{self.plant_id}/day",
            params={"lan": "en", "date": date_str, "id": self.plant_id},
        )
        infos = data.get("infos") or []
        series: dict[str, list[dict[str, Any]]] = {}
        units: dict[str, str] = {}
        for info in infos:
            label = (info.get("label") or info.get("name") or "unknown").lower()
            series[label] = info.get("records") or []
            units[label] = str(info.get("unit") or "W").lower()

        def _scale(label: str) -> float:
            return 1000.0 if units.get(label) == "kw" else 1.0

        pv = {r["time"]: float(r.get("value") or 0) * _scale("pv") for r in series.get("pv", [])}
        load_key = "load" if "load" in series else "consumption"
        load = {
            r["time"]: float(r.get("value") or 0) * _scale(load_key)
            for r in series.get(load_key, [])
        }
        batt_key = "battery" if "battery" in series else "batt"
        battery = {
            r["time"]: float(r.get("value") or 0) * _scale(batt_key)
            for r in series.get(batt_key, [])
        }
        grid = {r["time"]: float(r.get("value") or 0) * _scale("grid") for r in series.get("grid", [])}
        soc_series = {
            r["time"]: float(r["value"])
            for r in series.get("soc", [])
            if r.get("value") is not None
        }

        all_times = sorted(
            set(pv.keys())
            | set(load.keys())
            | set(battery.keys())
            | set(grid.keys())
            | set(soc_series.keys())
        )
        points: list[HistoricalPoint] = []
        for t in all_times:
            pv_val = pv.get(t, 0.0)
            load_val = load.get(t, 0.0)
            batt_val = battery.get(t, 0.0)
            grid_val = grid.get(t, 0.0)
            soc_val = soc_series.get(t)
            if pv_val == 0 and load_val == 0 and batt_val == 0 and grid_val == 0 and soc_val is None:
                continue
            # Sol-Ark battery series uses negative for charging, positive for discharging
            points.append(
                HistoricalPoint(
                    timestamp=f"{date_str}T{t}:00",
                    soc=soc_val,
                    pv_power=max(0.0, pv_val),
                    load_power=max(0.0, load_val),
                    battery_power=abs(batt_val),
                    grid_power=grid_val,
                    is_charging=batt_val < 0,
                )
            )
        return points

    def set_backup_reserve(
        self, reserve_pct: float, dry_run: bool = True
    ) -> ControlActionResult:
        if not 0.0 <= reserve_pct <= 100.0:
            raise ValueError("reserve_pct must be between 0 and 100")

        target_int = int(round(reserve_pct))
        prev = self._last_set_reserve_pct

        if not self.inverter_sn:
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_backup_reserve",
                dry_run=dry_run,
                previous_value=prev,
                new_value=target_int,
                message=(
                    "SOLARK_INVERTER_SN is required to write settings to a Sol-Ark inverter."
                ),
            )

        if dry_run:
            return ControlActionResult(
                success=True,
                adapter=self.name,
                action="set_backup_reserve",
                dry_run=True,
                previous_value=prev,
                new_value=target_int,
                message=(
                    f"[DRY RUN] Would set Sol-Ark TOU reserve target (cap1) on "
                    f"SN {self.inverter_sn} to {target_int}%."
                ),
            )

        if not self.is_live_control_allowed():
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_backup_reserve",
                dry_run=False,
                previous_value=prev,
                new_value=target_int,
                message=(
                    "Live hardware control is disabled on this host. Set "
                    "SOLAR_ALLOW_CONTROL=1 to permit non-dry-run inverter writes."
                ),
            )

        self._request_json(
            "POST",
            f"/api/v1/inverter/setting/{self.inverter_sn}/set",
            json_body={"sn": self.inverter_sn, "cap1": str(target_int)},
        )
        self._last_set_reserve_pct = target_int
        return ControlActionResult(
            success=True,
            adapter=self.name,
            action="set_backup_reserve",
            dry_run=False,
            previous_value=prev,
            new_value=target_int,
            message=f"Updated Sol-Ark TOU reserve target (cap1) to {target_int}%.",
        )

    def set_operation_mode(
        self, mode: InverterMode | str, dry_run: bool = True
    ) -> ControlActionResult:
        normalized = InverterMode(mode) if isinstance(mode, str) else mode
        prev = self._last_set_mode

        if normalized not in _MODE_MAP:
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=dry_run,
                previous_value=prev,
                new_value=normalized.value,
                message=(
                    f"Sol-Ark Cloud API does not support '{normalized.value}'. "
                    f"Supported modes: {', '.join(m.value for m in _MODE_MAP)}."
                ),
            )

        if not self.inverter_sn:
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=dry_run,
                previous_value=prev,
                new_value=normalized.value,
                message=(
                    "SOLARK_INVERTER_SN is required to write operating mode to a Sol-Ark inverter."
                ),
            )

        payload = _MODE_MAP[normalized]
        if dry_run:
            return ControlActionResult(
                success=True,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=True,
                previous_value=prev,
                new_value=normalized.value,
                message=(
                    f"[DRY RUN] Would set Sol-Ark mode on SN {self.inverter_sn} to "
                    f"'{normalized.value}' (params: {payload})."
                ),
            )

        if not self.is_live_control_allowed():
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=False,
                previous_value=prev,
                new_value=normalized.value,
                message=(
                    "Live hardware control is disabled on this host. Set "
                    "SOLAR_ALLOW_CONTROL=1 to permit non-dry-run inverter writes."
                ),
            )

        self._request_json(
            "POST",
            f"/api/v1/inverter/setting/{self.inverter_sn}/set",
            json_body={"sn": self.inverter_sn, **payload},
        )
        self._last_set_mode = normalized.value
        return ControlActionResult(
            success=True,
            adapter=self.name,
            action="set_operation_mode",
            dry_run=False,
            previous_value=prev,
            new_value=normalized.value,
            message=f"Updated Sol-Ark mode to '{normalized.value}'.",
        )
