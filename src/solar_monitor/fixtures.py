"""Sanitized hardware fixture capture for community adapter verification.

Allows owners of any solar inverter (Enphase, SolarEdge, Tesla Powerwall,
Fronius, Modbus TCP, Home Assistant, MQTT, Sol-Ark) to capture a compact,
PII-scrubbed JSON snapshot of their adapter's live normalized + raw telemetry
and attach it safely to a GitHub Issue or PR for permanent regression testing.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from solar_monitor import __version__
from solar_monitor.adapters import get_adapter
from solar_monitor.adapters.base import redact_secrets

_SECRET_KEY_SUBSTRINGS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "private_key",
    "access_key",
)

_PII_KEY_COMPACT = {
    "email",
    "phone",
    "mobile",
    "address",
    "street",
    "city",
    "zip",
    "zipcode",
    "postal",
    "username",
    "nickname",
    "owner",
    "installer",
    "principal",
    "master",
    "user",
    "sitename",
    "plantname",
    "hostname",
    "host",
    "ip",
    "ipaddress",
}

_ID_KEY_COMPACT = {
    "sn",
    "gsn",
    "serial",
    "serialnumber",
    "invertersn",
    "gatewaysn",
    "siteid",
    "plantid",
    "systemid",
    "deviceid",
    "pvsystemid",
    "stationid",
    "gatewayid",
    "accountid",
}

_COORD_KEY_COMPACT = {"lat", "lon", "lng", "latitude", "longitude"}

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_PLANT_SN_RE = re.compile(r"(?i)\b(Plant|Site|SN|Serial)\s+#?[A-Za-z0-9_-]{4,}\b")


def sanitize_string(text: str, *, extra_literals: tuple[str, ...] = ()) -> str:
    """Scrub emails, JWTs, bearer tokens, IPv4 addresses, query secrets, and IDs from text."""
    s = redact_secrets(text)
    s = _BEARER_RE.sub("Bearer <REDACTED_TOKEN>", s)
    s = _JWT_RE.sub("<REDACTED_JWT>", s)
    s = _EMAIL_RE.sub("<REDACTED_EMAIL>", s)
    s = _IPV4_RE.sub("<REDACTED_IP>", s)
    s = _PLANT_SN_RE.sub(lambda m: f"{m.group(1)} <REDACTED_ID>", s)
    for lit in extra_literals:
        if lit and len(lit) >= 4:
            s = s.replace(lit, "<REDACTED_ID>")
    return s


def sanitize_payload(
    value: Any,
    *,
    _key: str = "",
    extra_literals: tuple[str, ...] = (),
) -> Any:
    """Recursively scrub secrets, PII, serial numbers, GPS coordinates, and IPs."""
    key_l = _key.strip().lower()
    key_compact = re.sub(r"[^a-z0-9]", "", key_l)

    if key_compact:
        if any(tok.replace("_", "") in key_compact for tok in _SECRET_KEY_SUBSTRINGS):
            return "<REDACTED_SECRET>"
        if key_compact in _COORD_KEY_COMPACT:
            return 0.0
        if key_compact in _ID_KEY_COMPACT:
            return "<REDACTED_ID>"
        if key_compact in _PII_KEY_COMPACT:
            if key_compact == "email":
                return "<REDACTED_EMAIL>"
            if key_compact in ("ip", "ipaddress", "host", "hostname"):
                return "<REDACTED_HOST>"
            return "<REDACTED_PII>"

    if isinstance(value, dict):
        return {
            str(k): sanitize_payload(v, _key=str(k), extra_literals=extra_literals)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize_payload(item, extra_literals=extra_literals) for item in value]
    if isinstance(value, tuple):
        return [sanitize_payload(item, extra_literals=extra_literals) for item in value]
    if isinstance(value, str):
        if key_compact in ("firmwareversion", "version", "masterver", "hmiver", "softver"):
            return redact_secrets(value)
        return sanitize_string(value, extra_literals=extra_literals)
    return value


def capture_sanitized_fixture(
    adapter_name: str | None = None,
    *,
    include_history: bool = False,
) -> dict[str, Any]:
    """Capture a live, PII-scrubbed hardware fixture bundle from the selected adapter."""
    adapter = get_adapter(adapter_name)
    health = adapter.health_check()
    info = adapter.get_system_info()
    flow = adapter.get_power_flow()
    stats = adapter.get_energy_stats()

    # Keep raw payload sanitized for schema/contract verification
    flow_dict = flow.to_dict()
    if flow.raw is not None:
        flow_dict["raw"] = flow.raw

    history_sample: list[dict[str, Any]] = []
    if include_history and info.capabilities.historical_backfill:
        today = datetime.now().strftime("%Y-%m-%d")
        try:
            pts = adapter.get_historical_day(today)
            if pts:
                # Sample up to 12 evenly spaced points so fixture stays compact
                step = max(1, len(pts) // 12)
                history_sample = [p.to_dict() for p in pts[::step][:12]]
        except Exception as exc:
            history_sample = [{"error": sanitize_string(str(exc))}]

    bundle: dict[str, Any] = {
        "schema_version": "1.0",
        "solar_monitor_version": __version__,
        "adapter": info.adapter,
        "connection_mode": info.connection_mode,
        "captured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "redacted": True,
        "health": health.to_dict(),
        "system_info": info.to_dict(),
        "power_flow": flow_dict,
        "energy_stats": stats.to_dict(),
    }
    if include_history:
        bundle["historical_day_sample"] = history_sample

    extra_literals = tuple(
        v
        for v in (info.site_id, info.site_name)
        if v and v not in ("demo", "demo-home-01", "Demo Home Solar")
    )
    return sanitize_payload(bundle, extra_literals=extra_literals)
