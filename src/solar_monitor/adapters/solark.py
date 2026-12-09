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
                "user-agent": "SolarMonitor/0.2 (Universal Home Solar MCP)",
            }
        )
        self._token_expires: float = 0.0
        self._last_set_reserve_pct: int | None = None
        self._last_set_mode: str | None = None
        self._discovered_sn: str | None = None
        self._meta_cache: dict[str, Any] = {}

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

    def _resolve_inverter_sn(self) -> str:
        """Return configured inverter SN, or auto-discover the primary plant inverter."""
        if self.inverter_sn:
            return self.inverter_sn
        if self._discovered_sn is not None:
            return self._discovered_sn
        try:
            data = self._request_json(
                "GET",
                f"/api/v1/plant/{self.plant_id}/inverters",
                params={"page": 1, "limit": 10, "status": -1, "sn": "", "type": -2},
            )
            infos = data.get("infos") or []
            for item in infos:
                if isinstance(item, dict) and item.get("sn"):
                    self._discovered_sn = str(item["sn"])
                    return self._discovered_sn
        except Exception as exc:
            logger.debug("Sol-Ark inverter SN auto-discovery skipped: %s", exc)
        self._discovered_sn = ""
        return ""

    def _safe_get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            res = self._request_json("GET", path, params=params)
            return res if isinstance(res, dict) else {}
        except Exception as exc:
            logger.debug("Optional Sol-Ark endpoint %s unavailable: %s", path, exc)
            return {}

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

        battery_temp_c: float | None = None
        inverter_detail: dict[str, Any] = {}
        sn = self._resolve_inverter_sn()
        if sn:
            batt = self._safe_get(f"/api/v1/inverter/battery/{sn}/realtime", {"lan": "en"})
            if any(k in batt for k in ("bmsTemp", "temp", "bmsVolt", "voltage")):
                raw_temp = batt.get("bmsTemp") if batt.get("bmsTemp") is not None else batt.get("temp")
                if raw_temp not in (None, ""):
                    try:
                        t_val = float(raw_temp)
                        if -40.0 <= t_val <= 100.0 and t_val != 0.0:
                            battery_temp_c = round(t_val, 1)
                    except (TypeError, ValueError):
                        pass
                inverter_detail["battery"] = {
                    k: batt.get(k)
                    for k in ("bmsVolt", "voltage", "bmsCurrent", "bmsTemp", "chargeVolt", "capacity")
                    if batt.get(k) is not None
                }

            grid_rt = self._safe_get(f"/api/v1/inverter/grid/{sn}/realtime", {"lan": "en"})
            if "status" in grid_rt or "fac" in grid_rt:
                g_status = grid_rt.get("status")
                g_fac = float(grid_rt.get("fac") or 0.0)
                if g_status is not None:
                    grid_connected = bool(int(g_status) != 0 or g_fac > 10.0)
                inverter_detail["grid"] = {
                    "status": g_status,
                    "frequency_hz": g_fac,
                    "phases": grid_rt.get("vip"),
                }

            pv_in = self._safe_get(f"/api/v1/inverter/{sn}/realtime/input")
            if isinstance(pv_in.get("pvIV"), list):
                inverter_detail["mppt_strings"] = [
                    {
                        "string": s.get("pvNo"),
                        "voltage_v": float(s.get("vpv") or 0.0),
                        "current_a": float(s.get("ipv") or 0.0),
                        "power_w": float(s.get("ppv") or 0.0),
                    }
                    for s in pv_in["pvIV"]
                    if isinstance(s, dict)
                ]

            ac_out = self._safe_get(f"/api/v1/inverter/{sn}/realtime/output")
            if "fac" in ac_out and isinstance(ac_out.get("vip"), list):
                inverter_detail["ac_output"] = {
                    "frequency_hz": float(ac_out.get("fac") or 0.0),
                    "power_w": float(ac_out.get("pac") or 0.0),
                    "phases": ac_out.get("vip"),
                }

        raw_payload = dict(data)
        if inverter_detail:
            raw_payload["inverter_detail"] = inverter_detail

        return PowerFlow(
            soc=soc,
            pv_power=max(0.0, pv_power),
            load_power=max(0.0, load_power),
            battery_power=abs(raw_batt),
            grid_power=grid_power,
            is_charging=is_charging,
            grid_connected=grid_connected,
            generator_power=max(0.0, gen_power),
            battery_temp_c=battery_temp_c,
            adapter=self.name,
            site_id=self.plant_id,
            raw=raw_payload,
        )

    def get_energy_stats(self) -> EnergyStats:
        data = self._request_json("GET", f"/api/v1/plant/{self.plant_id}/realtime")
        etoday = _first_float(data, "etoday")
        emonth = _first_float(data, "emonth")
        eyear = _first_float(data, "eyear")
        etotal = _first_float(data, "etotal")

        load_today: float | None = None
        grid_import: float | None = None
        grid_export: float | None = None
        batt_chg: float | None = None
        batt_dischg: float | None = None

        sn = self._resolve_inverter_sn()
        if sn:
            load_rt = self._safe_get(f"/api/v1/inverter/load/{sn}/realtime", {"lan": "en"})
            if load_rt.get("dailyUsed") not in (None, ""):
                load_today = round(float(load_rt["dailyUsed"]), 2)

            batt_rt = self._safe_get(f"/api/v1/inverter/battery/{sn}/realtime", {"lan": "en"})
            if batt_rt.get("etodayChg") not in (None, ""):
                batt_chg = round(float(batt_rt["etodayChg"]), 2)
            if batt_rt.get("etodayDischg") not in (None, ""):
                batt_dischg = round(float(batt_rt["etodayDischg"]), 2)

            grid_rt = self._safe_get(f"/api/v1/inverter/grid/{sn}/realtime", {"lan": "en"})
            if grid_rt.get("etodayFrom") not in (None, ""):
                grid_import = round(float(grid_rt["etodayFrom"]), 2)
            if grid_rt.get("etodayTo") not in (None, ""):
                grid_export = round(float(grid_rt["etodayTo"]), 2)

        self_consumption: float | None = None
        if etoday > 0 and grid_export is not None:
            self_consumption = round(
                max(0.0, min(100.0, ((etoday - grid_export) / etoday) * 100.0)), 1
            )

        return EnergyStats(
            etoday=etoday,
            emonth=emonth,
            eyear=eyear,
            etotal=etotal,
            load_today_kwh=load_today,
            grid_import_today_kwh=grid_import,
            grid_export_today_kwh=grid_export,
            battery_charge_today_kwh=batt_chg,
            battery_discharge_today_kwh=batt_dischg,
            self_consumption_pct=self_consumption,
        )

    @staticmethod
    def _decode_operation_mode(settings: dict[str, Any]) -> str | None:
        if "sysWorkMode" not in settings:
            return None
        work_mode = str(settings.get("sysWorkMode"))
        tou_on = _parse_bool(settings.get("peakAndVallery"), default=False)
        grid_chg = _parse_bool(settings.get("sdChargeOn"), default=False)
        if tou_on:
            return InverterMode.TIME_OF_USE.value
        if work_mode == "1" and grid_chg:
            return InverterMode.BACKUP_ONLY.value
        if work_mode == "2":
            return InverterMode.SELF_CONSUMPTION.value
        return f"work_mode_{work_mode}"

    def get_system_info(self) -> SystemInfo:
        default_site_name = str(
            self._get_cfg("site_name", "SOLAR_SITE_NAME", "")
        ).strip()
        default_model = str(
            self._get_cfg("inverter_model", "SOLARK_INVERTER_MODEL", "")
        ).strip()

        site_name = default_site_name or f"Sol-Ark Plant {self.plant_id}"
        inverter_model = default_model or "Sol-Ark Hybrid"
        firmware_version: str | None = None
        backup_reserve: float | None = self._last_set_reserve_pct
        operation_mode: str | None = self._last_set_mode

        if self._authenticated or (self.username and self.password and self.plant_id != "0"):
            if not self._meta_cache:
                plant = self._safe_get(f"/api/v1/plant/{self.plant_id}")
                if plant.get("name"):
                    self._meta_cache["site_name"] = str(plant["name"])
                if plant.get("totalPower"):
                    self._meta_cache["total_power_kw"] = float(plant["totalPower"])
                sn = self._resolve_inverter_sn()
                if sn:
                    inv = self._safe_get(f"/api/v1/inverter/{sn}")
                    ver = inv.get("version") or {}
                    if isinstance(ver, dict) and ver.get("masterVer"):
                        hmi = ver.get("hmiVer")
                        self._meta_cache["firmware_version"] = (
                            f"{ver['masterVer']} (HMI {hmi})" if hmi else str(ver["masterVer"])
                        )
                    rate_w = inv.get("ratePower")
                    if rate_w:
                        kw = round(float(rate_w) / 1000.0, 1)
                        kw_str = str(int(kw)) if kw == int(kw) else str(kw)
                        self._meta_cache["inverter_model"] = f"Sol-Ark {kw_str}kW Hybrid"

                    settings = self._safe_get(f"/api/v1/common/setting/{sn}/read")
                    mode = self._decode_operation_mode(settings)
                    if mode is not None:
                        self._meta_cache["operation_mode"] = mode
                    cap_key = "cap1" if _parse_bool(settings.get("peakAndVallery")) else "batteryLowCap"
                    if settings.get(cap_key) not in (None, ""):
                        self._meta_cache["backup_reserve_pct"] = float(settings[cap_key])

            if not default_site_name and self._meta_cache.get("site_name"):
                site_name = self._meta_cache["site_name"]
            if not default_model and self._meta_cache.get("inverter_model"):
                inverter_model = self._meta_cache["inverter_model"]
            firmware_version = self._meta_cache.get("firmware_version")
            if backup_reserve is None:
                backup_reserve = self._meta_cache.get("backup_reserve_pct")
            if operation_mode is None:
                operation_mode = self._meta_cache.get("operation_mode")

        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=self.plant_id,
            site_name=site_name,
            inverter_model=inverter_model,
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            backup_reserve_pct=backup_reserve,
            operation_mode=operation_mode,
            firmware_version=firmware_version,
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
