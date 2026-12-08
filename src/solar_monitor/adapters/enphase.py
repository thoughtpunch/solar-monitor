"""Enphase Energy adapter (Enlighten Cloud API v4 + Local IQ Gateway / Envoy)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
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
    EnergyStats,
    HistoricalPoint,
    PowerFlow,
    SystemInfo,
)

logger = logging.getLogger(__name__)

ENPHASE_CLOUD_BASE = "https://api.enphaseenergy.com/api/v4"


class EnphaseAdapter(BaseSolarAdapter):
    """Adapter for Enphase IQ microinverters and IQ Battery systems."""

    name = "enphase"
    display_name = "Enphase (Enlighten v4 / Local IQ Gateway)"
    manufacturer = "Enphase Energy"
    description = (
        "Supports Enphase IQ microinverters & IQ Batteries via direct local IQ "
        "Gateway (Envoy) LAN endpoints or Enlighten Cloud API v4."
    )
    docs_url = "https://developer-v4.enphase.com/docs.html"
    capabilities = AdapterCapabilities(
        realtime_flow=True,
        energy_stats=True,
        historical_backfill=True,
        local_api=True,
        cloud_api=True,
        set_backup_reserve=False,
        set_operation_mode=False,
        grid_charge_control=False,
        multi_site=True,
    )
    config_fields = (
        AdapterConfigField(
            env_var="ENPHASE_LOCAL_HOST",
            description="Local IQ Gateway IP/hostname (e.g. envoy.local) for direct LAN polling",
            required=False,
            example="envoy.local",
        ),
        AdapterConfigField(
            env_var="ENPHASE_LOCAL_TOKEN",
            description="Local IQ Gateway JWT bearer token (for firmware 7+)",
            required=False,
            secret=True,
        ),
        AdapterConfigField(
            env_var="ENPHASE_API_KEY",
            description="Enphase Developer Portal API key (for Cloud API v4)",
            required=False,
            secret=True,
        ),
        AdapterConfigField(
            env_var="ENPHASE_ACCESS_TOKEN",
            description="Enlighten OAuth2 access token (for Cloud API v4)",
            required=False,
            secret=True,
        ),
        AdapterConfigField(
            env_var="ENPHASE_SYSTEM_ID",
            description="Enlighten System ID (for Cloud API v4)",
            required=False,
            example="1234567",
        ),
        AdapterConfigField(
            env_var="ENPHASE_VERIFY_SSL",
            description="Verify TLS certificates for local gateway (true/false; set false for self-signed Envoy certs)",
            required=False,
            default="true",
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.local_host: str = str(
            self._get_cfg("local_host", "ENPHASE_LOCAL_HOST", "")
        ).strip()
        self.local_token: str = str(
            self._get_cfg("local_token", "ENPHASE_LOCAL_TOKEN", "")
        )
        self.api_key: str = str(self._get_cfg("api_key", "ENPHASE_API_KEY", ""))
        self.access_token: str = str(
            self._get_cfg("access_token", "ENPHASE_ACCESS_TOKEN", "")
        )
        self.system_id: str = str(
            self._get_cfg("system_id", "ENPHASE_SYSTEM_ID", "")
        )
        verify_raw = str(
            self._get_cfg("verify_ssl", "ENPHASE_VERIFY_SSL", "true")
        ).lower()
        self.verify_ssl: bool = verify_raw in ("1", "true", "yes")
        self.timeout: float = float(
            self._get_cfg("timeout", "SOLAR_HTTP_TIMEOUT", 15.0)
        )
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    @property
    def is_local(self) -> bool:
        return bool(self.local_host)

    def get_capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            realtime_flow=True,
            energy_stats=True,
            historical_backfill=not self.is_local,
            local_api=self.is_local,
            cloud_api=not self.is_local,
            set_backup_reserve=False,
            set_operation_mode=False,
            grid_charge_control=False,
            multi_site=True,
        )

    def authenticate(self) -> None:
        if self.is_local:
            if self.local_token:
                self.session.headers["Authorization"] = f"Bearer {self.local_token}"
            self._authenticated = True
            logger.info("Configured Enphase local IQ Gateway at %s", self.local_host)
            return

        if not self.api_key or not self.access_token or not self.system_id:
            raise AuthenticationError(
                "Enphase requires either ENPHASE_LOCAL_HOST (local mode) or "
                "ENPHASE_API_KEY, ENPHASE_ACCESS_TOKEN, and ENPHASE_SYSTEM_ID (cloud mode)."
            )
        self.session.headers["Authorization"] = f"Bearer {self.access_token}"
        self.session.headers["key"] = self.api_key
        self._authenticated = True
        logger.info("Configured Enphase Enlighten Cloud API v4 for system %s", self.system_id)

    def _local_url(self, path: str) -> tuple[str, bool]:
        raw = self.local_host.rstrip("/")
        if raw.startswith("https://"):
            return f"{raw}{path}", True
        if raw.startswith("http://"):
            return f"{raw}{path}", False
        use_https = bool(self.local_token)
        scheme = "https" if use_https else "http"
        return f"{scheme}://{raw}{path}", use_https

    def _local_get(self, path: str) -> Any:
        if not self._authenticated:
            self.authenticate()
        url, use_https = self._local_url(path)
        try:
            resp = self.session.get(
                url,
                timeout=self.timeout,
                verify=self.verify_ssl if use_https else True,
            )
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as exc:
            raise SolarAdapterError(
                f"Enphase local gateway error: {redact_secrets(str(exc))}"
            ) from exc

    def _cloud_get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._authenticated:
            self.authenticate()
        try:
            resp = self.session.get(
                f"{ENPHASE_CLOUD_BASE}{path}",
                params=params,
                headers={"key": self.api_key},
                timeout=self.timeout,
            )
            if resp.status_code == 401:
                raise AuthenticationError("Enphase Enlighten OAuth token unauthorized (401)")
            resp.raise_for_status()
            return resp.json()
        except AuthenticationError:
            raise
        except requests.RequestException as exc:
            raise SolarAdapterError(
                f"Enphase Cloud API error: {redact_secrets(str(exc))}"
            ) from exc

    def get_power_flow(self) -> PowerFlow:
        if self.is_local:
            return self._get_local_power_flow()
        return self._get_cloud_power_flow()

    def _get_local_power_flow(self) -> PowerFlow:
        prod_data = self._local_get("/production.json?details=1")
        pv_power = 0.0
        load_power = 0.0
        grid_power = 0.0
        soc = 0.0
        battery_power = 0.0
        is_charging = False
        has_eim_prod = False

        for item in prod_data.get("production", []):
            active = int(item.get("activeCount", 1))
            if item.get("type") == "eim" and active > 0:
                pv_power = max(0.0, float(item.get("wNow") or 0.0))
                has_eim_prod = True
                break
        if not has_eim_prod:
            for item in prod_data.get("production", []):
                if item.get("type") == "inverters":
                    pv_power = max(0.0, float(item.get("wNow") or 0.0))
                    break

        for item in prod_data.get("consumption", []):
            if int(item.get("activeCount", 1)) <= 0:
                continue
            mtype = item.get("measurementType")
            if mtype == "total-consumption":
                load_power = max(0.0, float(item.get("wNow") or 0.0))
            elif mtype == "net-consumption":
                grid_power = float(item.get("wNow") or 0.0)

        storage_list = [
            s for s in (prod_data.get("storage") or []) if int(s.get("activeCount", 1)) > 0
        ]
        if storage_list:
            st = storage_list[0]
            soc = float(st.get("percentFull") or 0.0)
            raw_batt = float(st.get("wNow") or 0.0)
            is_charging = raw_batt < 0
            battery_power = abs(raw_batt)
        else:
            # IQ Battery (Ensemble) live SOC fallback when legacy storage block is empty
            try:
                inv_list = self._local_get("/ivp/ensemble/inventory")
                if isinstance(inv_list, list):
                    socs: list[float] = []
                    for group in inv_list:
                        if group.get("type") == "ENCHARGE":
                            for dev in group.get("devices") or []:
                                if dev.get("percentFull") is not None:
                                    socs.append(float(dev["percentFull"]))
                    if socs:
                        soc = round(sum(socs) / len(socs), 1)
            except Exception:
                pass

        return PowerFlow(
            soc=soc,
            pv_power=pv_power,
            load_power=load_power,
            battery_power=battery_power,
            grid_power=grid_power,
            is_charging=is_charging,
            adapter=self.name,
            site_id=self.local_host,
            raw=prod_data,
        )

    def _get_cloud_power_flow(self) -> PowerFlow:
        summary = self._cloud_get(f"/systems/{self.system_id}/summary")
        pv_power = max(0.0, float(summary.get("current_power") or 0.0))
        soc = float(summary.get("battery_soc") or 0.0)
        load_power = 0.0
        battery_power = 0.0
        is_charging = False
        have_consumption = False

        try:
            batt = self._cloud_get(
                f"/systems/{self.system_id}/telemetry/battery",
                params={"granularity": "day"},
            )
            intervals = batt.get("intervals") or []
            if intervals:
                last = intervals[-1]
                soc = float(last.get("soc", {}).get("percent", soc))
                charge_w = float(last.get("charge", {}).get("enwh", 0.0)) * 4.0
                discharge_w = float(last.get("discharge", {}).get("enwh", 0.0)) * 4.0
                net_batt = charge_w - discharge_w
                is_charging = net_batt > 0
                battery_power = abs(net_batt)
        except Exception as exc:
            logger.debug("Enphase cloud battery telemetry unavailable: %s", exc)

        try:
            cons = self._cloud_get(
                f"/systems/{self.system_id}/telemetry/consumption_meter",
                params={"granularity": "day"},
            )
            intervals = cons.get("intervals") or []
            if intervals:
                load_power = max(0.0, float(intervals[-1].get("enwh") or 0.0) * 4.0)
                have_consumption = True
        except Exception as exc:
            logger.debug("Enphase cloud consumption telemetry unavailable: %s", exc)

        if have_consumption:
            signed_batt = -battery_power if is_charging else battery_power
            grid_power = load_power - pv_power - signed_batt
        else:
            grid_power = 0.0

        return PowerFlow(
            soc=soc,
            pv_power=pv_power,
            load_power=load_power,
            battery_power=battery_power,
            grid_power=grid_power,
            is_charging=is_charging,
            adapter=self.name,
            site_id=self.system_id,
            raw=summary,
        )

    def get_energy_stats(self) -> EnergyStats:
        if self.is_local:
            prod_data = self._local_get("/production.json?details=1")
            etoday = 0.0
            etotal = 0.0
            load_today = None
            has_eim = False
            for item in prod_data.get("production", []):
                if item.get("type") == "eim" and int(item.get("activeCount", 1)) > 0:
                    etoday = float(item.get("whToday") or 0.0) / 1000.0
                    etotal = float(item.get("whLifetime") or 0.0) / 1000.0
                    has_eim = True
                    break
            if not has_eim:
                for item in prod_data.get("production", []):
                    if item.get("type") == "inverters":
                        etoday = float(item.get("whToday") or 0.0) / 1000.0
                        etotal = float(item.get("whLifetime") or 0.0) / 1000.0
                        break
            for item in prod_data.get("consumption", []):
                if (
                    item.get("measurementType") == "total-consumption"
                    and int(item.get("activeCount", 1)) > 0
                ):
                    load_today = float(item.get("whToday") or 0.0) / 1000.0
            return EnergyStats(
                etoday=round(etoday, 3),
                etotal=round(etotal, 3),
                load_today_kwh=round(load_today, 3) if load_today is not None else None,
            )

        summary = self._cloud_get(f"/systems/{self.system_id}/summary")
        return EnergyStats(
            etoday=round(float(summary.get("energy_today") or 0.0) / 1000.0, 3),
            etotal=round(float(summary.get("energy_lifetime") or 0.0) / 1000.0, 3),
        )

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=self.local_host if self.is_local else (self.system_id or "enphase"),
            site_name=str(
                self._get_cfg("site_name", "SOLAR_SITE_NAME", "Enphase IQ System")
            ),
            inverter_model="Enphase IQ Microinverters + IQ Battery",
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            connection_mode="local" if self.is_local else "cloud",
            capabilities=self.get_capabilities(),
        )

    def get_historical_day(self, date_str: str) -> list[HistoricalPoint]:
        if self.is_local:
            raise UnsupportedOperationError(
                "Local IQ Gateway does not retain multi-day interval history; "
                "configure Enphase Cloud API v4 credentials for historical backfill."
            )

        local_tz = datetime.now().astimezone().tzinfo
        day_start = int(
            datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=local_tz).timestamp()
        )
        prod = self._cloud_get(
            f"/systems/{self.system_id}/telemetry/production_micro",
            params={"start_at": day_start, "granularity": "day"},
        )
        points: list[HistoricalPoint] = []
        for interval in prod.get("intervals") or []:
            end_at = int(interval.get("end_at", 0))
            ts = datetime.fromtimestamp(end_at, tz=timezone.utc).astimezone(local_tz).strftime(
                "%Y-%m-%dT%H:%M:%S"
            )
            pv_w = max(0.0, float(interval.get("powr") or 0.0))
            points.append(
                HistoricalPoint(
                    timestamp=ts,
                    soc=None,
                    pv_power=pv_w,
                    load_power=0.0,
                    battery_power=0.0,
                    grid_power=0.0,
                    is_charging=False,
                )
            )
        return points
