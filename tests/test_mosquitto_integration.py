"""Live integration test against a real Eclipse Mosquitto MQTT v3.1.1 broker.

Runs automatically in GitHub Actions CI (and locally whenever MOSQUITTO_HOST is set).
Skipped cleanly when running offline unit tests without a broker.
"""

from __future__ import annotations

import os
import socket

import pytest

from solar_monitor.adapters import MqttSolarAdapter
from solar_monitor.adapters.mqtt import (
    SimpleMQTTReader,
    _encode_remaining_length,
    _encode_utf8,
)

MOSQUITTO_HOST = os.getenv("MOSQUITTO_HOST", "").strip()
MOSQUITTO_PORT = int(os.getenv("MOSQUITTO_PORT", "1883"))


def _publish_retained(host: str, port: int, messages: dict[str, str]) -> None:
    """Publish retained MQTT v3.1.1 messages to a real broker using raw TCP sockets."""
    connect_pkt = SimpleMQTTReader.build_connect_packet("solar-ci-pub")
    with socket.create_connection((host, port), timeout=5.0) as sock:
        sock.settimeout(5.0)
        sock.sendall(connect_pkt)
        connack = sock.recv(4)
        assert len(connack) >= 4 and connack[0] == 0x20 and connack[3] == 0x00

        for topic, value in messages.items():
            body = _encode_utf8(topic) + value.encode("utf-8")
            # Fixed header 0x31 = PUBLISH (0x30) + RETAIN flag (0x01)
            pkt = bytes([0x31]) + _encode_remaining_length(len(body)) + body
            sock.sendall(pkt)

        # DISCONNECT cleanly
        sock.sendall(b"\xe0\x00")


@pytest.mark.skipif(not MOSQUITTO_HOST, reason="MOSQUITTO_HOST not configured")
def test_mqtt_adapter_against_real_eclipse_mosquitto():
    prefix = "solar_assistant"
    _publish_retained(
        MOSQUITTO_HOST,
        MOSQUITTO_PORT,
        {
            f"{prefix}/total/battery_state_of_charge/state": "84.5",
            f"{prefix}/inverter_1/pv_power/state": "5200",
            f"{prefix}/inverter_1/load_power/state": "1350",
            f"{prefix}/total/battery_power/state": "3850",
            f"{prefix}/inverter_1/grid_power/state": "-120",
            f"{prefix}/total/pv_energy/state": "28.4",
            f"{prefix}/total/load_energy/state": "12.9",
        },
    )

    adapter = MqttSolarAdapter(
        {
            "host": MOSQUITTO_HOST,
            "port": MOSQUITTO_PORT,
            "prefix": prefix,
            "collect_seconds": 0.6,
        }
    )
    adapter.authenticate()

    flow = adapter.get_power_flow()
    assert flow.soc == 84.5
    assert flow.pv_power == 5200.0
    assert flow.load_power == 1350.0
    assert flow.battery_power == 3850.0
    assert flow.is_charging is True
    assert flow.grid_power == -120.0

    stats = adapter.get_energy_stats()
    assert stats.etoday == 28.4
    assert stats.load_today_kwh == 12.9
