"""Tesla Powerwall & Solar adapter (Fleet Cloud API + Local Powerwall Gateway)."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import requests

from solar_monitor.adapters.base import (
    AuthenticationError,
    BaseSolarAdapter,
    SolarAdapterError,
    UnsupportedOperationError,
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

TESLA_API_BASE = "https://fleet-api.prd.na.vn.cloud.tesla.com"

# Only map modes that Tesla's `/operation` endpoint genuinely implements.
_TESLA_MODE_MAP: dict[InverterMode, str] = {
    InverterMode.SELF_CONSUMPTION: "self_consumption",
    InverterMode.TIME_OF_USE: "autonomous",
    InverterMode.BACKUP_ONLY: "backup",
}


class TeslaAdapter(BaseSolarAdapter):
    """Adapter for Tesla Powerwall and Tesla Solar systems."""

    name = "tesla"
    display_name = "Tesla Powerwall & Solar (Fleet API / Local Gateway)"
    manufacturer = "Tesla Energy"
    description = (
        "Real-time telemetry, historical energy/power series, and opt-in backup "
        "reserve / operating mode control for Tesla Powerwall & Solar systems."
    )
    docs_url = "https://developer.tesla.com/docs/fleet-api/endpoints/energy"
    capabilities = AdapterCapabilities(
        realtime_flow=True,
        energy_stats=True,
        historical_backfill=True,
        local_api=True,
        cloud_api=True,
        set_backup_reserve=True,
        set_operation_mode=True,
        grid_charge_control=False,
        multi_site=True,
    )
    config_fields = (
        AdapterConfigField(
            env_var="TESLA_ACCESS_TOKEN",
            description="Tesla Fleet/Owner OAuth2 Bearer access token (cloud mode)",
            required=False,
            secret=True,
        ),
        AdapterConfigField(
            env_var="TESLA_SITE_ID",
            description="Tesla Energy Site ID (cloud mode)",
            required=False,
            example="22521234567890",
        ),
        AdapterConfigField(
            env_var="TESLA_API_BASE",
            description="Override Tesla Fleet API regional base URL",
            required=False,
            default=TESLA_API_BASE,
        ),
        AdapterConfigField(
            env_var="TESLA_GATEWAY_IP",
            description="Local Powerwall Gateway IP address (Powerwall 2 / Gateway 2 LAN)",
            required=False,
            example="192.168.1.50",
        ),
        AdapterConfigField(
            env_var="TESLA_GATEWAY_EMAIL",
            description="Customer email for local Powerwall Gateway login",
            required=False,
            example="you@example.com",
        ),
        AdapterConfigField(
            env_var="TESLA_GATEWAY_PASSWORD",
            description="Local Powerwall Gateway password",
            required=False,
            secret=True,
        ),
        AdapterConfigField(
            env_var="TESLA_VERIFY_SSL",
            description="Verify TLS certificates for local gateway (true/false; set false for self-signed Gateway certs)",
            required=False,
            default="true",
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.access_token: str = str(
            self._get_cfg("access_token", "TESLA_ACCESS_TOKEN", "")
        )
        self.site_id: str = str(self._get_cfg("site_id", "TESLA_SITE_ID", ""))
        self.api_base: str = str(
            self._get_cfg("api_base", "TESLA_API_BASE", TESLA_API_BASE)
        ).rstrip("/")
        self.gateway_ip: str = str(
            self._get_cfg("gateway_ip", "TESLA_GATEWAY_IP", "")
        ).strip()
        self.gateway_email: str = str(
            self._get_cfg("gateway_email", "TESLA_GATEWAY_EMAIL", "")
        )
        self.gateway_password: str = str(
            self._get_cfg("gateway_password", "TESLA_GATEWAY_PASSWORD", "")
        )
        verify_raw = str(
            self._get_cfg("verify_ssl", "TESLA_VERIFY_SSL", "true")
        ).lower()
        self.verify_ssl: bool = verify_raw in ("1", "true", "yes")
        self.timeout: float = float(
            self._get_cfg("timeout", "SOLAR_HTTP_TIMEOUT", 15.0)
        )
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self._last_set_reserve_pct: int | None = None
        self._last_set_mode: str | None = None

    @property
    def is_local(self) -> bool:
        return bool(self.gateway_ip) and not (self.access_token and self.site_id)

    def get_capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            realtime_flow=True,
            energy_stats=True,
            historical_backfill=not self.is_local,
            local_api=self.is_local,
            cloud_api=not self.is_local,
            set_backup_reserve=not self.is_local,
            set_operation_mode=not self.is_local,
            grid_charge_control=False,
            multi_site=not self.is_local,
        )

    def authenticate(self) -> None:
        if self.is_local:
            if self.gateway_password:
                resp = self.session.post(
                    f"https://{self.gateway_ip}/api/login/Basic",
                    json={
                        "username": "customer",
                        "email": self.gateway_email,
                        "password": self.gateway_password,
                        "force_sm_off": False,
                    },
                    timeout=self.timeout,
                    verify=self.verify_ssl,
                )
                if resp.status_code >= 400:
                    raise AuthenticationError(
                        f"Tesla local gateway login failed (HTTP {resp.status_code})"
                    )
            self._authenticated = True
            logger.info("Authenticated with local Tesla Powerwall Gateway %s", self.gateway_ip)
            return

        if not self.access_token or not self.site_id:
            raise AuthenticationError(
                "Tesla requires TESLA_ACCESS_TOKEN + TESLA_SITE_ID (cloud) "
                "or TESLA_GATEWAY_IP (local gateway)."
            )
        self.session.headers["Authorization"] = f"Bearer {self.access_token}"
        self._authenticated = True
        logger.info("Configured Tesla Fleet API for energy site %s", self.site_id)

    def _cloud_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self._authenticated:
            self.authenticate()
        try:
            resp = self.session.request(
                method,
                f"{self.api_base}{path}",
                params=params,
                json=json_body,
                timeout=self.timeout,
            )
            if resp.status_code == 401:
                raise AuthenticationError("Tesla API token expired or unauthorized (401)")
            resp.raise_for_status()
            payload = resp.json()
            return payload.get("response", payload)
        except AuthenticationError:
            raise
        except requests.RequestException as exc:
            raise SolarAdapterError(
                f"Tesla API error: {redact_secrets(str(exc))}"
            ) from exc

    def _local_get(self, path: str, retry_auth: bool = True) -> dict[str, Any]:
        if not self._authenticated:
            self.authenticate()
        resp = self.session.get(
            f"https://{self.gateway_ip}{path}",
            timeout=self.timeout,
            verify=self.verify_ssl,
        )
        if resp.status_code in (401, 403) and retry_auth and self.gateway_password:
            self._authenticated = False
            self.authenticate()
            return self._local_get(path, retry_auth=False)
        resp.raise_for_status()
        return resp.json()

    def get_power_flow(self) -> PowerFlow:
        if self.is_local:
            agg = self._local_get("/api/meters/aggregates")
            soe = self._local_get("/api/system_status/soe")
            grid_st = self._local_get("/api/system_status/grid_status")

            pv_power = max(0.0, float((agg.get("solar") or {}).get("instant_power") or 0.0))
            load_power = max(0.0, float((agg.get("load") or {}).get("instant_power") or 0.0))
            grid_power = float((agg.get("site") or {}).get("instant_power") or 0.0)
            batt_raw = float((agg.get("battery") or {}).get("instant_power") or 0.0)
            is_charging = batt_raw < 0

            # Tesla local SOE includes a 5% bottom hardware buffer; rescale to match app SOC
            raw_pct = float(soe.get("percentage") or 0.0)
            soc = round(max(0.0, min(100.0, (raw_pct - 5.0) / 0.95)), 1)

            grid_connected = (
                str(grid_st.get("grid_status", "SystemGridConnected"))
                == "SystemGridConnected"
            )
            return PowerFlow(
                soc=soc,
                pv_power=pv_power,
                load_power=load_power,
                battery_power=abs(batt_raw),
                grid_power=grid_power,
                is_charging=is_charging,
                grid_connected=grid_connected,
                adapter=self.name,
                site_id=self.gateway_ip,
                raw={"aggregates": agg, "soe": soe},
            )

        data = self._cloud_request(
            "GET", f"/api/1/energy_sites/{self.site_id}/live_status"
        )
        soc = float(data.get("percentage_charged") or 0.0)
        pv_power = max(0.0, float(data.get("solar_power") or 0.0))
        load_power = max(0.0, float(data.get("load_power") or 0.0))
        grid_power = float(data.get("grid_power") or 0.0)
        batt_raw = float(data.get("battery_power") or 0.0)
        is_charging = batt_raw < 0
        grid_connected = str(data.get("grid_status", "Active")).lower() in (
            "active",
            "systemgridconnected",
        )
        return PowerFlow(
            soc=soc,
            pv_power=pv_power,
            load_power=load_power,
            battery_power=abs(batt_raw),
            grid_power=grid_power,
            is_charging=is_charging,
            grid_connected=grid_connected,
            generator_power=max(0.0, float(data.get("generator_power") or 0.0)),
            adapter=self.name,
            site_id=self.site_id,
            raw=data,
        )

    def get_energy_stats(self) -> EnergyStats:
        if self.is_local:
            agg = self._local_get("/api/meters/aggregates")
            etotal = float((agg.get("solar") or {}).get("energy_exported") or 0.0) / 1000.0
            return EnergyStats(etoday=0.0, etotal=round(etotal, 3))

        hist = self._cloud_request(
            "GET",
            f"/api/1/energy_sites/{self.site_id}/calendar_history",
            params={"kind": "energy", "period": "day"},
        )
        series = hist.get("time_series") or []
        etoday = sum(float(row.get("solar_energy_exported") or 0.0) for row in series) / 1000.0
        grid_import = sum(float(row.get("grid_energy_imported") or 0.0) for row in series) / 1000.0
        grid_export = (
            sum(
                float(row.get("grid_energy_exported_from_solar") or 0.0)
                + float(row.get("grid_energy_exported_from_battery") or 0.0)
                for row in series
            )
            / 1000.0
        )
        load_today = (
            sum(
                float(row.get("consumer_energy_imported_from_solar") or 0.0)
                + float(row.get("consumer_energy_imported_from_battery") or 0.0)
                + float(row.get("consumer_energy_imported_from_grid") or 0.0)
                for row in series
            )
            / 1000.0
        )
        return EnergyStats(
            etoday=round(etoday, 3),
            load_today_kwh=round(load_today, 3),
            grid_import_today_kwh=round(grid_import, 3),
            grid_export_today_kwh=round(grid_export, 3),
        )

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=self.gateway_ip if self.is_local else (self.site_id or "tesla"),
            site_name=str(
                self._get_cfg("site_name", "SOLAR_SITE_NAME", "Tesla Powerwall Home")
            ),
            inverter_model="Tesla Powerwall",
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            backup_reserve_pct=self._last_set_reserve_pct,
            operation_mode=self._last_set_mode,
            connection_mode="local" if self.is_local else "cloud",
            capabilities=self.get_capabilities(),
        )

    def get_historical_day(self, date_str: str) -> list[HistoricalPoint]:
        if self.is_local:
            raise UnsupportedOperationError(
                "Local Powerwall Gateway does not expose historical day series; "
                "configure TESLA_ACCESS_TOKEN and TESLA_SITE_ID for cloud backfill."
            )

        local_tz = datetime.now().astimezone().tzinfo
        day_start = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=local_tz)
        day_end = day_start.replace(hour=23, minute=59, second=59)

        hist = self._cloud_request(
            "GET",
            f"/api/1/energy_sites/{self.site_id}/calendar_history",
            params={
                "kind": "power",
                "period": "day",
                "start_date": day_start.isoformat(),
                "end_date": day_end.isoformat(),
            },
        )
        points: list[HistoricalPoint] = []
        for row in hist.get("time_series") or []:
            raw_ts = str(row.get("timestamp", ""))
            if not raw_ts:
                continue
            try:
                ts_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                if ts_dt.tzinfo is not None:
                    ts_dt = ts_dt.astimezone(local_tz).replace(tzinfo=None)
                ts = ts_dt.strftime("%Y-%m-%dT%H:%M:%S")
            except ValueError:
                ts = raw_ts[:19]
            pv_w = max(0.0, float(row.get("solar_power") or 0.0))
            batt_raw = float(row.get("battery_power") or 0.0)
            grid_w = float(row.get("grid_power") or 0.0)
            gen_w = max(0.0, float(row.get("generator_power") or 0.0))
            load_w = max(0.0, pv_w + batt_raw + grid_w + gen_w)
            points.append(
                HistoricalPoint(
                    timestamp=ts,
                    soc=None,
                    pv_power=pv_w,
                    load_power=load_w,
                    battery_power=abs(batt_raw),
                    grid_power=grid_w,
                    is_charging=batt_raw < 0,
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

        if self.is_local:
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_backup_reserve",
                dry_run=dry_run,
                previous_value=prev,
                new_value=target_int,
                message="Tesla backup reserve updates require Cloud Fleet API credentials.",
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
                    f"[DRY RUN] Would set Tesla Powerwall backup_reserve_percent "
                    f"to {target_int}%."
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
                    "SOLAR_ALLOW_CONTROL=1 to permit non-dry-run Powerwall writes."
                ),
            )

        self._cloud_request(
            "POST",
            f"/api/1/energy_sites/{self.site_id}/backup",
            json_body={"backup_reserve_percent": target_int},
        )
        self._last_set_reserve_pct = target_int
        return ControlActionResult(
            success=True,
            adapter=self.name,
            action="set_backup_reserve",
            dry_run=False,
            previous_value=prev,
            new_value=target_int,
            message=f"Updated Tesla Powerwall backup reserve to {target_int}%.",
        )

    def set_operation_mode(
        self, mode: InverterMode | str, dry_run: bool = True
    ) -> ControlActionResult:
        normalized = InverterMode(mode) if isinstance(mode, str) else mode
        prev = self._last_set_mode

        if normalized not in _TESLA_MODE_MAP:
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=dry_run,
                previous_value=prev,
                new_value=normalized.value,
                message=(
                    f"Tesla Fleet API /operation does not support '{normalized.value}'. "
                    f"Supported modes: {', '.join(m.value for m in _TESLA_MODE_MAP)}."
                ),
            )

        if self.is_local:
            return ControlActionResult(
                success=False,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=dry_run,
                previous_value=prev,
                new_value=normalized.value,
                message="Tesla operation mode updates require Cloud Fleet API credentials.",
            )

        tesla_mode = _TESLA_MODE_MAP[normalized]
        if dry_run:
            return ControlActionResult(
                success=True,
                adapter=self.name,
                action="set_operation_mode",
                dry_run=True,
                previous_value=prev,
                new_value=normalized.value,
                message=(
                    f"[DRY RUN] Would set Tesla Powerwall default_real_mode "
                    f"to '{tesla_mode}' ({normalized.value})."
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
                    "SOLAR_ALLOW_CONTROL=1 to permit non-dry-run Powerwall writes."
                ),
            )

        self._cloud_request(
            "POST",
            f"/api/1/energy_sites/{self.site_id}/operation",
            json_body={"default_real_mode": tesla_mode},
        )
        self._last_set_mode = normalized.value
        return ControlActionResult(
            success=True,
            adapter=self.name,
            action="set_operation_mode",
            dry_run=False,
            previous_value=prev,
            new_value=normalized.value,
            message=f"Updated Tesla Powerwall operation mode to '{tesla_mode}'.",
        )
