"""Local MQTT bridge adapter (SolarAssistant, Monitor-My-Solar, Venus OS).

Speaks MQTT v3.1.1 directly over stdlib TCP sockets with zero external
dependencies — connects, subscribes to the configured topic prefix, reads
retained solar/battery state payloads, and disconnects cleanly.
"""

from __future__ import annotations

import logging
import socket
import struct
import time
from typing import Any

from solar_monitor.adapters.base import (
    AuthenticationError,
    BaseSolarAdapter,
    SolarAdapterError,
)
from solar_monitor.models import (
    AdapterCapabilities,
    AdapterConfigField,
    EnergyStats,
    PowerFlow,
    SystemInfo,
)

logger = logging.getLogger(__name__)


def _encode_remaining_length(length: int) -> bytes:
    out = bytearray()
    while True:
        digit = length % 128
        length //= 128
        if length > 0:
            digit |= 0x80
        out.append(digit)
        if length == 0:
            break
    return bytes(out)


def _encode_utf8(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


class SimpleMQTTReader:
    """Minimal zero-dependency MQTT v3.1.1 client for reading retained topic snapshots."""

    def __init__(
        self,
        host: str,
        port: int = 1883,
        username: str = "",
        password: str = "",
        timeout: float = 3.0,
    ):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout

    def build_connect_packet(self, client_id: str = "solar-monitor") -> bytes:
        flags = 0x02  # Clean session
        payload = _encode_utf8(client_id)
        if self.username:
            flags |= 0x80
            payload += _encode_utf8(self.username)
        if self.password:
            flags |= 0x40
            payload += _encode_utf8(self.password)
        var_header = _encode_utf8("MQTT") + struct.pack(">BBH", 4, flags, 30)
        body = var_header + payload
        return bytes([0x10]) + _encode_remaining_length(len(body)) + body

    @staticmethod
    def build_subscribe_packet(topic_filter: str, packet_id: int = 1) -> bytes:
        body = struct.pack(">H", packet_id) + _encode_utf8(topic_filter) + bytes([0x00])
        return bytes([0x82]) + _encode_remaining_length(len(body)) + body

    @staticmethod
    def parse_publish_payload(header_byte: int, body: bytes) -> tuple[str, str]:
        if len(body) < 2:
            raise SolarAdapterError("Malformed MQTT PUBLISH packet")
        topic_len = struct.unpack(">H", body[:2])[0]
        topic = body[2 : 2 + topic_len].decode("utf-8", errors="replace")
        offset = 2 + topic_len
        qos = (header_byte >> 1) & 0x03
        if qos > 0:
            offset += 2  # Packet identifier present for QoS 1/2
        payload = body[offset:].decode("utf-8", errors="replace").strip()
        return topic, payload

    def collect_topics(
        self, topic_filter: str, collect_seconds: float = 0.8
    ) -> dict[str, str]:
        """Connect, subscribe, collect retained PUBLISH frames, and disconnect."""
        messages: dict[str, str] = {}
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(self.build_connect_packet())
                # Expect CONNACK (4 bytes: 0x20, 0x02, sp, return_code)
                connack = self._recv_exact(sock, 4)
                if connack[0] != 0x20 or connack[3] != 0:
                    raise AuthenticationError(
                        f"MQTT broker rejected connection (code {connack[3]})"
                    )

                sock.sendall(self.build_subscribe_packet(topic_filter))
                deadline = time.monotonic() + collect_seconds
                sock.settimeout(0.25)

                while time.monotonic() < deadline:
                    try:
                        first = sock.recv(1)
                        if not first:
                            break
                        header = first[0]
                        rem_len = self._read_remaining_length(sock)
                        body = self._recv_exact(sock, rem_len) if rem_len > 0 else b""
                        pkt_type = header >> 4
                        if pkt_type == 3:  # PUBLISH
                            topic, val = self.parse_publish_payload(header, body)
                            messages[topic] = val
                    except socket.timeout:
                        if messages:
                            break
                        continue

                try:
                    sock.sendall(b"\xe0\x00")  # DISCONNECT
                except OSError:
                    pass
                return messages
        except (AuthenticationError, SolarAdapterError):
            raise
        except OSError as exc:
            raise SolarAdapterError(
                f"MQTT broker connection failed ({self.host}:{self.port}): {exc}"
            ) from exc

    @staticmethod
    def _read_remaining_length(sock: socket.socket) -> int:
        mult = 1
        value = 0
        for _ in range(4):
            b = sock.recv(1)
            if not b:
                raise SolarAdapterError("MQTT socket closed while reading length")
            encoded = b[0]
            value += (encoded & 127) * mult
            if (encoded & 128) == 0:
                return value
            mult *= 128
        raise SolarAdapterError("Malformed MQTT remaining length")

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise SolarAdapterError("MQTT socket closed prematurely")
            buf.extend(chunk)
        return bytes(buf)


class MqttSolarAdapter(BaseSolarAdapter):
    """Local MQTT solar adapter supporting SolarAssistant and custom MQTT topics."""

    name = "mqtt"
    display_name = "MQTT / SolarAssistant (Direct Local Broker)"
    manufacturer = "Universal (SolarAssistant, Monitor-My-Solar, Venus OS)"
    description = (
        "Direct zero-cloud local MQTT v3.1.1 telemetry reader for SolarAssistant, "
        "Monitor-My-Solar, and custom inverter MQTT bridges."
    )
    docs_url = "https://solar-assistant.io/help/home-assistant/configuration"
    capabilities = AdapterCapabilities(
        realtime_flow=True,
        energy_stats=True,
        historical_backfill=False,
        local_api=True,
        cloud_api=False,
        set_backup_reserve=False,
        set_operation_mode=False,
        grid_charge_control=False,
        multi_site=False,
    )
    config_fields = (
        AdapterConfigField(
            env_var="MQTT_HOST",
            description="Local MQTT broker IP or hostname (e.g. solar-assistant.local)",
            required=True,
            example="192.168.1.90",
        ),
        AdapterConfigField(
            env_var="MQTT_PORT",
            description="MQTT TCP port (default 1883)",
            required=False,
            default="1883",
        ),
        AdapterConfigField(
            env_var="MQTT_USERNAME",
            description="Optional MQTT broker username",
            required=False,
        ),
        AdapterConfigField(
            env_var="MQTT_PASSWORD",
            description="Optional MQTT broker password",
            required=False,
            secret=True,
        ),
        AdapterConfigField(
            env_var="MQTT_TOPIC_PREFIX",
            description="Root MQTT topic prefix (default: solar_assistant)",
            required=False,
            default="solar_assistant",
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.host: str = str(self._get_cfg("host", "MQTT_HOST", "")).strip()
        self.port: int = int(self._get_cfg("port", "MQTT_PORT", 1883))
        self.username: str = str(self._get_cfg("username", "MQTT_USERNAME", ""))
        self.password: str = str(self._get_cfg("password", "MQTT_PASSWORD", ""))
        self.prefix: str = str(
            self._get_cfg("topic_prefix", "MQTT_TOPIC_PREFIX", "solar_assistant")
        ).strip("/")
        self.collect_seconds: float = float(
            self._get_cfg("collect_seconds", "MQTT_COLLECT_SECONDS", 0.8)
        )
        self.client = SimpleMQTTReader(
            self.host,
            port=self.port,
            username=self.username,
            password=self.password,
        )

    def authenticate(self) -> None:
        if not self.host:
            raise AuthenticationError(
                "Missing MQTT_HOST. Set MQTT_HOST to your local MQTT / SolarAssistant broker."
            )
        self.client.host = self.host
        self._authenticated = True

    def _snapshot(self) -> dict[str, str]:
        if not self._authenticated:
            self.authenticate()
        return self.client.collect_topics(
            f"{self.prefix}/#", collect_seconds=self.collect_seconds
        )

    def _pick(self, msgs: dict[str, str], suffixes: tuple[str, ...]) -> float:
        for suf in suffixes:
            full = f"{self.prefix}/{suf}"
            if full in msgs:
                try:
                    return float(msgs[full])
                except ValueError:
                    continue
        return 0.0

    def get_power_flow(self) -> PowerFlow:
        msgs = self._snapshot()
        soc = max(
            0.0,
            min(
                100.0,
                self._pick(
                    msgs,
                    (
                        "total/battery_state_of_charge/state",
                        "battery_1/state_of_charge/state",
                        "battery/soc",
                    ),
                ),
            ),
        )
        pv_w = max(
            0.0,
            self._pick(
                msgs,
                (
                    "inverter_1/pv_power/state",
                    "total/pv_power/state",
                    "pv/power",
                ),
            ),
        )
        load_w = max(
            0.0,
            self._pick(
                msgs,
                (
                    "inverter_1/load_power/state",
                    "total/load_power/state",
                    "load/power",
                ),
            ),
        )
        batt_raw = self._pick(
            msgs,
            (
                "total/battery_power/state",
                "battery_1/power/state",
                "battery/power",
            ),
        )
        grid_w = self._pick(
            msgs,
            (
                "inverter_1/grid_power/state",
                "total/grid_power/state",
                "grid/power",
            ),
        )
        # SolarAssistant convention: positive battery power = charging, negative = discharging
        is_charging = batt_raw > 0
        return PowerFlow(
            soc=round(soc, 1),
            pv_power=round(pv_w, 1),
            load_power=round(load_w, 1),
            battery_power=round(abs(batt_raw), 1),
            grid_power=round(grid_w, 1),
            is_charging=is_charging,
            grid_connected=True,
            adapter=self.name,
            site_id=f"{self.host}:{self.port}/{self.prefix}",
            raw={"topic_count": len(msgs)},
        )

    def get_energy_stats(self) -> EnergyStats:
        msgs = self._snapshot()
        etoday = max(
            0.0,
            self._pick(
                msgs,
                (
                    "total/pv_energy/state",
                    "inverter_1/pv_energy_today/state",
                    "pv/energy_today",
                ),
            ),
        )
        load_today = self._pick(
            msgs,
            ("total/load_energy/state", "inverter_1/load_energy_today/state"),
        )
        return EnergyStats(
            etoday=round(etoday, 3),
            load_today_kwh=round(load_today, 3) if load_today > 0 else None,
        )

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=f"{self.host}:{self.port}" if self.host else "mqtt",
            site_name=str(
                self._get_cfg("site_name", "SOLAR_SITE_NAME", "MQTT Solar Bridge")
            ),
            inverter_model="MQTT / SolarAssistant Bridge",
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            connection_mode="local",
            capabilities=self.get_capabilities(),
        )
