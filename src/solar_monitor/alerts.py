"""Alert handlers for macOS notifications, ntfy.sh, iMessage, and WhatsApp.

Alert philosophy: catch problems EARLY with escalating severity.
- Situational alerts fire based on time-of-day + conditions
- Separate cooldown buckets per severity allow warning -> critical escalation
- PII (phone numbers / Apple IDs) is never logged
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any

from solar_monitor.database import store_alert
from solar_monitor.forecast import (
    BATTERY_CAPACITY_WH,
    BATTERY_SAFETY_CUTOFF,
    BatteryForecast,
    OvernightForecast,
)

logger = logging.getLogger(__name__)

_cooldowns: dict[str, datetime] = {}


def reset_cooldowns() -> None:
    """Clear in-memory alert cooldowns (useful for testing)."""
    _cooldowns.clear()


def _cooldown_ok(alert_key: str, hours: float = 1.0) -> bool:
    last = _cooldowns.get(alert_key)
    if last is None:
        return True
    return (datetime.now() - last) > timedelta(hours=hours)


def _mark_sent(alert_key: str) -> None:
    _cooldowns[alert_key] = datetime.now()


def _escape_applescript(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def send_macos_notification(title: str, message: str, sound: str = "Sosumi") -> bool:
    """Send a macOS notification using osascript."""
    safe_msg = _escape_applescript(message)
    safe_title = _escape_applescript(title)
    safe_sound = _escape_applescript(sound)
    script = (
        f'display notification "{safe_msg}" with title "{safe_title}" '
        f'sound name "{safe_sound}"'
    )
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
        if res.returncode != 0:
            logger.warning("macOS notification exited with code %s", res.returncode)
            return False
        logger.info("macOS notification sent: %s", title)
        return True
    except Exception as e:
        logger.error("Failed to send macOS notification: %s", e)
        return False


def send_whatsapp_message(message: str, phone_number: str | None = None) -> bool:
    """Open WhatsApp with a pre-filled message."""
    phone = phone_number or os.getenv("WHATSAPP_PHONE")
    if not phone:
        return False

    phone_clean = phone.lstrip("+")
    encoded_msg = urllib.parse.quote(message)
    url = f"https://wa.me/{phone_clean}?text={encoded_msg}"

    try:
        res = subprocess.run(["open", url], capture_output=True, timeout=10)
        if res.returncode != 0:
            logger.warning("WhatsApp open exited with code %s", res.returncode)
            return False
        logger.info("WhatsApp notification triggered")
        return True
    except Exception as e:
        logger.error("Failed to open WhatsApp: %s", e)
        return False


_NTFY_PRIORITIES: dict[str, int] = {
    "min": 1,
    "low": 2,
    "default": 3,
    "high": 4,
    "urgent": 5,
    "max": 5,
}


def send_ntfy(title: str, message: str, priority: str | int = 3) -> bool:
    """Send push notification via ntfy.sh (uses integer priority per ntfy JSON schema)."""
    topic = os.getenv("NTFY_TOPIC")
    if not topic:
        return False

    ntfy_url = os.getenv("NTFY_URL", "https://ntfy.sh")
    prio_int = (
        priority
        if isinstance(priority, int)
        else _NTFY_PRIORITIES.get(str(priority).lower(), 3)
    )
    try:
        data = json.dumps(
            {
                "topic": topic,
                "title": title,
                "message": message,
                "priority": prio_int,
                "tags": ["battery", "solar"],
            }
        ).encode()
        req = urllib.request.Request(
            ntfy_url,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=10)
        logger.info("ntfy push sent: %s", title)
        return True
    except Exception as e:
        logger.error("Failed to send ntfy push: %s", e)
        return False


def send_imessage(message: str, recipient: str | None = None) -> bool:
    """Send iMessage via AppleScript — shows on all Apple devices."""
    to = recipient or os.getenv("IMESSAGE_TO")
    if not to:
        return False

    escaped_msg = _escape_applescript(message)
    escaped_to = _escape_applescript(to)
    script = f'''
    tell application "Messages"
        set targetService to 1st account whose service type = iMessage
        set targetBuddy to participant "{escaped_to}" of targetService
        send "{escaped_msg}" to targetBuddy
    end tell
    '''
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, timeout=15)
        if res.returncode != 0:
            logger.warning("iMessage AppleScript exited with code %s", res.returncode)
            return False
        logger.info("iMessage notification sent")
        return True
    except Exception as e:
        logger.error("Failed to send iMessage: %s", e)
        return False


def _send(
    alert_type: str,
    title: str,
    msg: str,
    sound: str = "Sosumi",
    whatsapp_phone: str | None = None,
    cooldown_key: str | None = None,
) -> None:
    """Send to configured notification channels, persist to SQLite, and record cooldown."""
    logger.warning("ALERT [%s]: %s — %s", alert_type, title, msg)

    try:
        store_alert(f"{title}: {msg}", alert_type=alert_type)
    except Exception as exc:
        logger.debug("Could not persist alert to SQLite: %s", exc)

    sent_any = False
    sent_any |= send_macos_notification(title, msg, sound=sound)

    priority = 5 if "critical" in alert_type.lower() or "🚨" in title else 4
    sent_any |= send_ntfy(title, msg, priority=priority)
    sent_any |= send_imessage(f"{title}\n{msg}")

    if whatsapp_phone:
        sent_any |= send_whatsapp_message(f"{title}\n\n{msg}", whatsapp_phone)

    if sent_any:
        _mark_sent(cooldown_key or alert_type)


def check_and_alert(
    forecast: BatteryForecast, whatsapp_phone: str | None = None
) -> None:
    """Check realtime forecast and send alerts if at risk (escalates warning -> critical)."""
    if forecast.risk_level in ("ok", "watch"):
        return

    key = f"realtime_{forecast.risk_level}"
    if not _cooldown_ok(key, hours=1):
        return

    hours = forecast.hours_until_empty
    hrs_str = (
        f"{int(hours)}h{int((hours % 1) * 60)}m"
        if hours < 100
        else ("N/A" if not forecast.will_deplete else "overnight")
    )

    msg = (
        f"SOC: {forecast.current_soc:.0f}% | "
        f"Drain: {forecast.drain_rate_w:.0f}W | "
        f"Empty in: {hrs_str} | "
        f"SOC@usable: {forecast.estimated_soc_at_usable:.0f}%"
    )
    sound = "Basso" if forecast.risk_level == "critical" else "Sosumi"
    emoji = "🚨" if forecast.risk_level == "critical" else "⚠️"
    _send(
        "realtime",
        f"{emoji} Battery {forecast.risk_level.upper()}",
        msg,
        sound=sound,
        whatsapp_phone=whatsapp_phone,
        cooldown_key=key,
    )


def check_overnight_alert(
    overnight: OvernightForecast, whatsapp_phone: str | None = None
) -> None:
    """Evening overnight forecast alerts (separate cooldowns per risk tier)."""
    if overnight.risk_level == "ok":
        return

    key = f"overnight_{overnight.risk_level}"
    if not _cooldown_ok(key, hours=2):
        return

    if overnight.risk_level == "critical":
        title = "🚨 BATTERY WILL RUN OUT TONIGHT"
        sound = "Basso"
    elif overnight.risk_level == "warning":
        title = "⚠️ Battery Warning — Tonight"
        sound = "Basso"
    else:
        title = "👀 Battery Watch — Tonight"
        sound = "Sosumi"

    msg = (
        f"SOC: {overnight.soc_at_sunset:.0f}% | "
        f"Night load: {overnight.avg_overnight_load_w:.0f}W\n"
        f"Tomorrow clouds: {overnight.tomorrow_cloud_pct:.0f}% | "
        f"SOC@usable: {overnight.estimated_soc_at_10am:.0f}%\n"
        f"{overnight.action_needed}"
    )
    _send(
        "overnight",
        title,
        msg,
        sound=sound,
        whatsapp_phone=whatsapp_phone,
        cooldown_key=key,
    )


def evaluate_situational_alerts(
    soc: float,
    load_power_w: float,
    pv_power_w: float,
    is_charging: bool,
    now: datetime | None = None,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
    safety_cutoff: float = BATTERY_SAFETY_CUTOFF,
    *,
    grid_connected: bool = False,
    grid_power_w: float = 0.0,
) -> list[dict[str, Any]]:
    """Pure diagnostic evaluation of situational alert rules (no side effects).

    When ``grid_connected=True`` and ``SOLAR_OFF_GRID`` is not enabled, grid-supplied
    batteries resting at their reserve floor do not trigger off-grid outage alarms.
    """
    dt = now or datetime.now()
    hour = dt.hour
    wh_per_pct = max(1.0, battery_capacity_wh / 100.0)
    off_grid_mode = os.getenv("SOLAR_OFF_GRID", "").lower() in ("1", "true", "yes")
    grid_supporting = grid_connected and not off_grid_mode and grid_power_w > 50.0
    triggered: list[dict[str, Any]] = []

    if 18 <= hour <= 23 and not is_charging and load_power_w > 0 and not grid_supporting:
        drain_pct_per_hour = load_power_w / wh_per_pct
        if drain_pct_per_hour > 10:
            hours_to_empty = max(0.0, (soc - safety_cutoff)) / drain_pct_per_hour
            triggered.append(
                {
                    "alert_type": "heavy_evening_drain",
                    "severity": "warning",
                    "cooldown_hours": 1.0,
                    "sound": "Sosumi",
                    "title": "🔥 Heavy Evening Drain",
                    "message": (
                        f"Draining ~{drain_pct_per_hour:.0f}%/hr at {load_power_w:.0f}W\n"
                        f"SOC: {soc:.0f}% — empty by ~{(dt + timedelta(hours=hours_to_empty)).strftime('%I:%M %p')}\n"
                        f"Consider turning off non-essentials"
                    ),
                }
            )

    if hour == 18 and soc < 70 and not grid_supporting:
        triggered.append(
            {
                "alert_type": "low_soc_6pm",
                "severity": "warning",
                "cooldown_hours": 12.0,
                "sound": "Basso",
                "title": "⚠️ Low Battery at Sunset",
                "message": (
                    f"SOC: {soc:.0f}% at 6pm — below 70% safety margin\n"
                    f"Load: {load_power_w:.0f}W | Reduce evening usage now"
                ),
            }
        )

    if hour == 22 and soc < 50 and not grid_supporting:
        hours_left = max(0.0, (soc - safety_cutoff)) / max(1.0, load_power_w / wh_per_pct)
        triggered.append(
            {
                "alert_type": "low_soc_10pm",
                "severity": "critical",
                "cooldown_hours": 12.0,
                "sound": "Basso",
                "title": "🚨 Low Battery at Bedtime",
                "message": (
                    f"SOC: {soc:.0f}% at 10pm with {load_power_w:.0f}W load\n"
                    f"~{hours_left:.0f}h until cutoff\n"
                    f"Turn off high-draw appliances to avoid overnight outage"
                ),
            }
        )

    if 9 <= hour <= 15 and pv_power_w > 500 and not is_charging and soc < 90:
        triggered.append(
            {
                "alert_type": "not_charging_daytime",
                "severity": "watch",
                "cooldown_hours": 2.0,
                "sound": "Sosumi",
                "title": "🔧 Battery Not Charging",
                "message": (
                    f"PV: {pv_power_w:.0f}W but battery not charging (SOC: {soc:.0f}%)\n"
                    f"Load: {load_power_w:.0f}W — load may be exceeding solar"
                ),
            }
        )

    if soc <= safety_cutoff + 5 and not is_charging and not grid_supporting:
        triggered.append(
            {
                "alert_type": "critical_soc",
                "severity": "critical",
                "cooldown_hours": 0.5,
                "sound": "Basso",
                "title": "🚨 BATTERY CRITICAL",
                "message": (
                    f"SOC: {soc:.0f}% — approaching {safety_cutoff:.0f}% safety cutoff\n"
                    f"Load: {load_power_w:.0f}W\n"
                    f"Shut down non-essential loads NOW"
                ),
            }
        )

    if 8 <= hour <= 16 and pv_power_w == 0:
        triggered.append(
            {
                "alert_type": "no_solar",
                "severity": "watch",
                "cooldown_hours": 4.0,
                "sound": "Sosumi",
                "title": "☁️ No Solar Production",
                "message": (
                    f"PV: 0W at {dt.strftime('%I:%M %p')}\n"
                    f"Could be heavy clouds, or check inverter/panels"
                ),
            }
        )

    return triggered


def check_situational_alerts(
    soc: float,
    load_power_w: float,
    pv_power_w: float,
    is_charging: bool,
    whatsapp_phone: str | None = None,
    now: datetime | None = None,
    battery_capacity_wh: float = BATTERY_CAPACITY_WH,
    safety_cutoff: float = BATTERY_SAFETY_CUTOFF,
    *,
    grid_connected: bool = False,
    grid_power_w: float = 0.0,
) -> list[dict[str, Any]]:
    """Evaluate situational rules and fire alerts whose cooldown has elapsed."""
    candidates = evaluate_situational_alerts(
        soc=soc,
        load_power_w=load_power_w,
        pv_power_w=pv_power_w,
        is_charging=is_charging,
        now=now,
        battery_capacity_wh=battery_capacity_wh,
        safety_cutoff=safety_cutoff,
        grid_connected=grid_connected,
        grid_power_w=grid_power_w,
    )
    fired: list[dict[str, Any]] = []
    for item in candidates:
        if _cooldown_ok(item["alert_type"], hours=item["cooldown_hours"]):
            phone = None if item["alert_type"] == "no_solar" else whatsapp_phone
            _send(
                item["alert_type"],
                item["title"],
                item["message"],
                sound=item["sound"],
                whatsapp_phone=phone,
            )
            fired.append(item)
    return fired
