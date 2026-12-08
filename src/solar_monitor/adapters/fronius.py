"""Fronius solar inverter adapter (Local Solar API v1 + Solar.web Cloud API)."""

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
    EnergyStats,
    HistoricalPoint,
    PowerFlow,
    SystemInfo,
)

logger = logging.getLogger(__name__)

FRONIUS_CLOUD_BASE = "https://api.solarweb.com/swqapi"


class FroniusAdapter(BaseSolarAdapter):
    """Adapter for Fronius GEN24 / Symo / Primo inverters with storage."""

    name = "fronius"
    display_name = "Fronius (Local Solar API v1 / Solar.web)"
    manufacturer = "Fronius International"
    description = (
        "Zero-auth local LAN polling via Fronius Solar API v1 (GEN24, Symo, "
        "Primo + BYD storage) or cloud polling via Fronius Solar.web Query API."
    )
    docs_url = "https://www.fronius.com/en/solar-energy/installers-partners/products-solutions/monitoring-digital-tools"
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
            env_var="FRONIUS_HOST",
            description="Local Fronius inverter IP/hostname for Solar API v1",
            required=False,
            example="192.168.1.100",
        ),
        AdapterConfigField(
            env_var="FRONIUS_ACCESS_KEY_ID",
            description="Fronius Solar.web Cloud AccessKeyId (cloud mode)",
            required=False,
            secret=True,
        ),
        AdapterConfigField(
            env_var="FRONIUS_ACCESS_KEY_VALUE",
            description="Fronius Solar.web Cloud AccessKeyValue (cloud mode)",
            required=False,
            secret=True,
        ),
        AdapterConfigField(
            env_var="FRONIUS_PV_SYSTEM_ID",
            description="Fronius Solar.web PV System UUID (cloud mode)",
            required=False,
            example="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.host: str = str(self._get_cfg("host", "FRONIUS_HOST", "")).strip()
        self.access_key_id: str = str(
            self._get_cfg("access_key_id", "FRONIUS_ACCESS_KEY_ID", "")
        )
        self.access_key_value: str = str(
            self._get_cfg("access_key_value", "FRONIUS_ACCESS_KEY_VALUE", "")
        )
        self.pv_system_id: str = str(
            self._get_cfg("pv_system_id", "FRONIUS_PV_SYSTEM_ID", "")
        )
        self.timeout: float = float(
            self._get_cfg("timeout", "SOLAR_HTTP_TIMEOUT", 15.0)
        )
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    @property
    def is_local(self) -> bool:
        return bool(self.host)

    def get_capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            realtime_flow=True,
            energy_stats=True,
            historical_backfill=self.is_local,
            local_api=self.is_local,
            cloud_api=not self.is_local,
            set_backup_reserve=False,
            set_operation_mode=False,
            grid_charge_control=False,
            multi_site=not self.is_local,
        )

    def authenticate(self) -> None:
        if self.is_local:
            self._authenticated = True
            logger.info("Configured Fronius local Solar API v1 at %s", self.host)
            return

        if not (self.access_key_id and self.access_key_value and self.pv_system_id):
            raise AuthenticationError(
                "Fronius requires FRONIUS_HOST (local Solar API v1) or "
                "FRONIUS_ACCESS_KEY_ID, FRONIUS_ACCESS_KEY_VALUE, and FRONIUS_PV_SYSTEM_ID (cloud)."
            )
        self.session.headers.update(
            {
                "AccessKeyId": self.access_key_id,
                "AccessKeyValue": self.access_key_value,
            }
        )
        self._authenticated = True
        logger.info("Configured Fronius Solar.web Cloud API for %s", self.pv_system_id)

    def _local_get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._authenticated:
            self.authenticate()
        base = self.host
        if not base.startswith(("http://", "https://")):
            base = f"http://{base}"
        try:
            resp = self.session.get(
                f"{base.rstrip('/')}{path}", params=params, timeout=self.timeout
            )
            resp.raise_for_status()
            payload = resp.json()
        except requests.RequestException as exc:
            raise SolarAdapterError(
                f"Fronius local API error: {redact_secrets(str(exc))}"
            ) from exc

        status = ((payload.get("Head") or {}).get("Status") or {})
        code = int(status.get("Code", 0))
        if code != 0:
            reason = status.get("Reason") or f"Status code {code}"
            raise SolarAdapterError(f"Fronius Solar API error ({code}): {reason}")
        return payload

    def _cloud_get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._authenticated:
            self.authenticate()
        try:
            resp = self.session.get(
                f"{FRONIUS_CLOUD_BASE}{path}", params=params, timeout=self.timeout
            )
            if resp.status_code in (401, 403):
                raise AuthenticationError(
                    f"Fronius Solar.web API unauthorized (HTTP {resp.status_code})"
                )
            resp.raise_for_status()
            return resp.json()
        except AuthenticationError:
            raise
        except requests.RequestException as exc:
            raise SolarAdapterError(
                f"Fronius Solar.web error: {redact_secrets(str(exc))}"
            ) from exc

    def get_power_flow(self) -> PowerFlow:
        if self.is_local:
            payload = self._local_get("/solar_api/v1/GetPowerFlowRealtimeData.fcgi")
            body = (payload.get("Body") or {}).get("Data") or {}
            site = body.get("Site") or {}
            inverters = body.get("Inverters") or {}

            pv_power = max(0.0, float(site.get("P_PV") or 0.0))
            # Fronius reports P_Load as negative when consuming
            raw_load = float(site.get("P_Load") or 0.0)
            load_power = abs(raw_load) if raw_load < 0 else max(0.0, raw_load)
            grid_power = float(site.get("P_Grid") or 0.0)
            # Fronius P_Akku: negative = charging, positive = discharging
            akku_raw = float(site.get("P_Akku") or 0.0)
            is_charging = akku_raw < 0

            socs = [
                float(inv["SOC"])
                for inv in inverters.values()
                if inv.get("SOC") is not None
            ]
            soc = round(sum(socs) / len(socs), 1) if socs else 0.0

            return PowerFlow(
                soc=soc,
                pv_power=pv_power,
                load_power=load_power,
                battery_power=abs(akku_raw),
                grid_power=grid_power,
                is_charging=is_charging,
                grid_connected=site.get("BackupMode") is not True
                and site.get("P_Grid") is not None,
                adapter=self.name,
                site_id=self.host,
                raw=body,
            )

        data = self._cloud_get(f"/pvsystems/{self.pv_system_id}/flowdata")
        channels = {
            c.get("channelName"): c.get("value")
            for c in ((data.get("data") or {}).get("channels") or [])
        }
        # Support official Solar.web Query API channel names (with legacy aliases)
        pv_power = max(
            0.0,
            float(channels.get("PowerPV") or channels.get("PowerOutput") or 0.0),
        )
        load_power = abs(float(channels.get("PowerLoad") or 0.0))
        if channels.get("PowerFeedIn") is not None:
            # Solar.web PowerFeedIn: positive = export, negative = import -> invert to canonical
            grid_power = -float(channels["PowerFeedIn"])
        else:
            grid_power = float(channels.get("PowerGrid") or 0.0)

        if channels.get("PowerBattCharge") is not None:
            # Solar.web PowerBattCharge: positive = charging, negative = discharging
            chg = float(channels["PowerBattCharge"])
            is_charging = chg > 0
            battery_power = abs(chg)
        else:
            batt_raw = float(channels.get("PowerBatt") or 0.0)
            is_charging = batt_raw < 0
            battery_power = abs(batt_raw)

        soc = float(channels.get("BattSOC") or channels.get("SOC") or 0.0)
        return PowerFlow(
            soc=soc,
            pv_power=pv_power,
            load_power=load_power,
            battery_power=battery_power,
            grid_power=grid_power,
            is_charging=is_charging,
            adapter=self.name,
            site_id=self.pv_system_id,
            raw=data,
        )

    def get_energy_stats(self) -> EnergyStats:
        if self.is_local:
            payload = self._local_get("/solar_api/v1/GetPowerFlowRealtimeData.fcgi")
            site = ((payload.get("Body") or {}).get("Data") or {}).get("Site") or {}
            return EnergyStats(
                etoday=round(float(site.get("E_Day") or 0.0) / 1000.0, 3),
                eyear=round(float(site.get("E_Year") or 0.0) / 1000.0, 3),
                etotal=round(float(site.get("E_Total") or 0.0) / 1000.0, 3),
                self_consumption_pct=(
                    float(site["rel_SelfConsumption"])
                    if site.get("rel_SelfConsumption") is not None
                    else None
                ),
            )

        today = datetime.now().strftime("%Y-%m-%d")
        data = self._cloud_get(
            f"/pvsystems/{self.pv_system_id}/aggrdata",
            params={"from": today, "to": today},
        )
        totals: dict[str, float] = {}
        for row in data.get("data") or []:
            for ch in row.get("channels") or []:
                name = ch.get("channelName")
                if name and ch.get("value") is not None:
                    totals[name] = totals.get(name, 0.0) + float(ch["value"])
        return EnergyStats(
            etoday=round(totals.get("EnergyProductionTotal", 0.0) / 1000.0, 3),
        )

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=self.host if self.is_local else (self.pv_system_id or "fronius"),
            site_name=str(
                self._get_cfg("site_name", "SOLAR_SITE_NAME", "Fronius Home Solar")
            ),
            inverter_model="Fronius GEN24 / Symo",
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            connection_mode="local" if self.is_local else "cloud",
            capabilities=self.get_capabilities(),
        )

    def get_historical_day(self, date_str: str) -> list[HistoricalPoint]:
        if not self.is_local:
            raise UnsupportedOperationError(
                "Fronius historical day archive is supported via local Solar API v1 (FRONIUS_HOST)."
            )

        payload = self._local_get(
            "/solar_api/v1/GetArchiveData.cgi",
            params={
                "Scope": "System",
                "StartDate": date_str,
                "EndDate": date_str,
                "Channel": ["PowerReal_PAC_Sum", "PowerReal_P_Sum"],
            },
        )
        data = (payload.get("Body") or {}).get("Data") or {}
        by_offset: dict[int, dict[str, float]] = {}
        for device_data in data.values():
            channels = device_data.get("Data") or {}
            for ch_name, ch_obj in channels.items():
                for sec_str, val in (ch_obj.get("Values") or {}).items():
                    sec = int(sec_str)
                    bucket = by_offset.setdefault(sec, {})
                    # Sum across multiple inverters/devices instead of overwriting
                    bucket[ch_name] = bucket.get(ch_name, 0.0) + float(val or 0.0)

        points: list[HistoricalPoint] = []
        for sec in sorted(by_offset.keys()):
            hh, rem = divmod(sec, 3600)
            mm, ss = divmod(rem, 60)
            ts = f"{date_str}T{hh:02d}:{mm:02d}:{ss:02d}"
            vals = by_offset[sec]
            pv_w = max(0.0, vals.get("PowerReal_PAC_Sum", 0.0))
            grid_w = vals.get("PowerReal_P_Sum", 0.0)
            load_w = max(0.0, pv_w + grid_w)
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
