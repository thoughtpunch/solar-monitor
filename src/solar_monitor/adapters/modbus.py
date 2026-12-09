"""Direct local SunSpec / Modbus TCP inverter adapter (zero cloud, zero C deps).

Speaks Modbus TCP (Function Code 0x03 Read Holding Registers) directly over
standard TCP sockets to Sol-Ark, Deye, Sunsynk, SolarEdge, Fronius, SMA,
Victron Venus OS, and generic SunSpec-compliant inverters on your local LAN.
"""

from __future__ import annotations

import logging
import socket
import struct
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

# Sol-Ark / Deye 64-bit hardware fault bitmask table (registers 103..106)
SOLARK_FAULT_CODES: dict[int, tuple[str, str]] = {
    1: ("F1", "DC_Inversed_Failure"),
    8: ("F8", "GFDI_Relay_Failure"),
    13: ("F13", "Grid_Mode_Change"),
    14: ("F14", "DC_OverCurr_Failure"),
    15: ("F15", "AC_OverCurr_Failure"),
    16: ("F16", "GFCI_Failure"),
    18: ("F18", "AC_OverCurr_Fault"),
    20: ("F20", "DC_OverCurr_Fault"),
    22: ("F22", "Emergency_Stop_Fault"),
    24: ("F24", "DC_Insulation_Fault"),
    26: ("F26", "Bus_Unbalance_Fault"),
    29: ("F29", "Parallel_CANBus_Fault"),
    30: ("F30", "AC_MainContactor_Fault"),
    34: ("F34", "AC_Overload_Fault"),
    35: ("F35", "AC_NoUtility_Fault"),
    40: ("F40", "Batt_Over_Current"),
    45: ("F45", "AC_UV_OverVolt_Fault"),
    47: ("F47", "AC_OverFreq_Fault"),
    48: ("F48", "AC_UnderFreq_Fault"),
    55: ("F55", "DC_VoltHigh_Fault"),
    56: ("F56", "DC_VoltLow_Fault"),
    58: ("F58", "BMS_Communication_Fault"),
    60: ("F60", "Gen_Volt_or_Freq_Fault"),
    63: ("F63", "Arc_Fault"),
    64: ("F64", "Heatsink_HighTemp_Fault"),
}


def decode_solark_fault_words(words: list[int]) -> list[dict[str, str]]:
    """Decode Sol-Ark Modbus fault words (registers 103..106) into active fault entries."""
    mask = 0
    for idx, word in enumerate(words[:4]):
        mask |= (int(word) & 0xFFFF) << (16 * idx)
    faults: list[dict[str, str]] = []
    for bit_idx, (code, name) in SOLARK_FAULT_CODES.items():
        if mask & (1 << (bit_idx - 1)):
            faults.append({"code": code, "name": name})
    return faults


# Vendor register profiles: (address, scale, signed)
# References: Sol-Ark/Deye Modbus map, SunSpec Alliance Models 101/103/124,
# Victron Venus OS Modbus TCP register list (unit 100), SolarEdge SunSpec map.
_PROFILES: dict[str, dict[str, Any]] = {
    "solark_deye": {
        "description": "Sol-Ark / Deye / Sunsynk hybrid inverters (RS485-to-TCP bridge or Modbus TCP)",
        "default_unit_id": 1,
        "registers": {
            "pv1_w": (186, 1.0, False),
            "pv2_w": (187, 1.0, False),
            "load_w": (178, 1.0, True),
            "grid_w": (169, 1.0, True),
            "batt_w": (190, 1.0, True),  # positive = discharging, negative = charging
            "soc": (184, 1.0, False),
            "etoday_kwh": (108, 0.1, False),
            "etotal_kwh": (96, 0.1, False),
        },
        "optional_registers": {
            "pv3_w": (188, 1.0, False),
            "gen_w": (166, 1.0, True),
            "grid_hz": (79, 0.01, False),
            "dcdc_temp_raw": (90, 0.1, False),  # offset -100 C
            "batt_temp_raw": (182, 0.1, False),  # offset -100 C
            "load_today_kwh": (84, 0.1, False),
            "batt_chg_today_kwh": (70, 0.1, False),
            "batt_dischg_today_kwh": (71, 0.1, False),
            "grid_import_today_kwh": (76, 0.1, False),
            "grid_export_today_kwh": (77, 0.1, False),
            "fault_w1": (103, 1.0, False),
            "fault_w2": (104, 1.0, False),
            "fault_w3": (105, 1.0, False),
            "fault_w4": (106, 1.0, False),
        },
    },
    "sunspec": {
        "description": "Generic SunSpec Alliance Model 101/103 + Storage (base 40000)",
        "default_unit_id": 1,
        "magic_address": 40000,  # 'SunS' = 0x5375, 0x6E53
        "registers": {
            "pv_w": (40083, 1.0, True),
            "pv_sf": (40084, 1.0, True),
            "soc": (40351, 0.01, False),
            "load_w": (40087, 1.0, True),
            "grid_w": (40085, 1.0, True),
            "batt_w": (40355, 1.0, True),
        },
    },
    "victron": {
        "description": "Victron Venus OS / Cerbo GX Modbus TCP (com.victronenergy.system, unit 100)",
        "default_unit_id": 100,
        "registers": {
            "pv_dc_w": (850, 1.0, False),
            "pv_ac_w": (808, 1.0, False),
            "load_w": (817, 1.0, False),
            "grid_w": (820, 1.0, True),
            "batt_w": (842, 1.0, True),  # positive = charging on Victron (inverted below)
            "soc": (843, 1.0, False),
        },
        "victron_batt_sign": True,
    },
    "solaredge": {
        "description": "SolarEdge local SunSpec Modbus TCP (port 1502 or 502)",
        "default_unit_id": 1,
        "registers": {
            "pv_w": (40083, 1.0, True),
            "pv_sf": (40084, 1.0, True),
            "grid_w": (40206, 1.0, True),
            "grid_sf": (40210, 1.0, True),
            "batt_w": (62836, 1.0, True),
            "soc": (62852, 1.0, False),
        },
    },
}


class SimpleModbusTCPClient:
    """Zero-dependency pure-Python Modbus TCP client (FC03 Read Holding Registers)."""

    def __init__(self, host: str, port: int = 502, unit_id: int = 1, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.timeout = timeout
        self._tx_id = 0

    def _next_tx_id(self) -> int:
        self._tx_id = (self._tx_id % 65535) + 1
        return self._tx_id

    @staticmethod
    def build_read_holding_frame(
        tx_id: int, unit_id: int, address: int, count: int
    ) -> bytes:
        """Build a Modbus TCP MBAP + FC03 (Read Holding Registers) request frame."""
        pdu = struct.pack(">BHH", 0x03, address, count)
        mbap = struct.pack(">HHHB", tx_id, 0x0000, len(pdu) + 1, unit_id)
        return mbap + pdu

    @staticmethod
    def parse_read_holding_response(frame: bytes, expected_tx_id: int) -> list[int]:
        """Parse a Modbus TCP FC03 response frame into unsigned 16-bit register integers."""
        if len(frame) < 9:
            raise SolarAdapterError(f"Truncated Modbus TCP response ({len(frame)} bytes)")
        tx_id, proto_id, _length, _unit = struct.unpack(">HHHB", frame[:7])
        if tx_id != expected_tx_id or proto_id != 0:
            raise SolarAdapterError("Modbus TCP transaction/protocol header mismatch")
        func_code = frame[7]
        if func_code & 0x80:
            exc_code = frame[8]
            raise SolarAdapterError(f"Modbus exception response (code 0x{exc_code:02X})")
        if func_code != 0x03:
            raise SolarAdapterError(f"Unexpected Modbus function code 0x{func_code:02X}")
        byte_count = frame[8]
        payload = frame[9 : 9 + byte_count]
        if len(payload) < byte_count or byte_count % 2 != 0:
            raise SolarAdapterError("Malformed Modbus register payload")
        count = byte_count // 2
        return list(struct.unpack(f">{count}H", payload))

    def read_holding_registers(self, address: int, count: int = 1) -> list[int]:
        tx_id = self._next_tx_id()
        req = self.build_read_holding_frame(tx_id, self.unit_id, address, count)
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(req)
                header = self._recv_exact(sock, 7)
                _, _, length, _ = struct.unpack(">HHHB", header)
                remaining = max(0, length - 1)
                body = self._recv_exact(sock, remaining)
                return self.parse_read_holding_response(header + body, tx_id)
        except SolarAdapterError:
            raise
        except OSError as exc:
            raise SolarAdapterError(
                f"Modbus TCP connection failed ({self.host}:{self.port}): {exc}"
            ) from exc

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise SolarAdapterError("Modbus TCP socket closed prematurely")
            buf.extend(chunk)
        return bytes(buf)


def _to_signed_16(val: int) -> int:
    return val - 65536 if val >= 32768 else val


class ModbusSolarAdapter(BaseSolarAdapter):
    """Direct local LAN SunSpec / Modbus TCP inverter adapter."""

    name = "modbus"
    display_name = "SunSpec / Modbus TCP (Direct Local Hardware)"
    manufacturer = "Universal (Sol-Ark, Deye, SolarEdge, Fronius, Victron, SMA)"
    description = (
        "Direct zero-cloud local LAN Modbus TCP polling via pure-Python FC03 "
        "register reads. Supports Sol-Ark/Deye, SunSpec, SolarEdge, and Victron profiles."
    )
    docs_url = "https://sunspec.org/specifications/"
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
            env_var="MODBUS_HOST",
            description="Local inverter or RS485-to-Ethernet Modbus TCP gateway IP",
            required=True,
            example="192.168.1.120",
        ),
        AdapterConfigField(
            env_var="MODBUS_PORT",
            description="Modbus TCP port (502 standard, 1502 for SolarEdge)",
            required=False,
            default="502",
        ),
        AdapterConfigField(
            env_var="MODBUS_UNIT_ID",
            description="Modbus Slave/Unit ID (1 for most inverters, 100 for Victron)",
            required=False,
            default="1",
        ),
        AdapterConfigField(
            env_var="MODBUS_PROFILE",
            description="Register map profile: solark_deye | sunspec | victron | solaredge",
            required=False,
            default="solark_deye",
        ),
    )

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.host: str = str(self._get_cfg("host", "MODBUS_HOST", "")).strip()
        self.profile: str = str(
            self._get_cfg("profile", "MODBUS_PROFILE", "solark_deye")
        ).strip().lower()
        if self.profile not in _PROFILES:
            valid = ", ".join(sorted(_PROFILES.keys()))
            raise SolarAdapterError(
                f"Unknown MODBUS_PROFILE '{self.profile}'. Valid profiles: {valid}"
            )
        default_unit = _PROFILES[self.profile]["default_unit_id"]
        self.port: int = int(self._get_cfg("port", "MODBUS_PORT", 502))
        self.unit_id: int = int(self._get_cfg("unit_id", "MODBUS_UNIT_ID", default_unit))
        self.timeout: float = float(self._get_cfg("timeout", "SOLAR_HTTP_TIMEOUT", 5.0))
        self.client = SimpleModbusTCPClient(
            self.host, port=self.port, unit_id=self.unit_id, timeout=self.timeout
        )

    def authenticate(self) -> None:
        if not self.host:
            raise AuthenticationError(
                "Missing MODBUS_HOST. Set MODBUS_HOST to your inverter/gateway LAN IP."
            )
        self.client.host = self.host
        self._authenticated = True

    def _read_reg(self, address: int, scale: float = 1.0, signed: bool = False) -> float:
        raw = self.client.read_holding_registers(address, 1)[0]
        val = _to_signed_16(raw) if signed else raw
        return float(val) * scale

    def get_power_flow(self) -> PowerFlow:
        if not self._authenticated:
            self.authenticate()

        prof = _PROFILES[self.profile]
        regs: dict[str, tuple[int, float, bool]] = prof["registers"]
        values: dict[str, float] = {}
        for name, (addr, scale, signed) in regs.items():
            if name.endswith("_kwh"):
                continue
            values[name] = self._read_reg(addr, scale=scale, signed=signed)

        optional_regs: dict[str, tuple[int, float, bool]] = prof.get("optional_registers", {})
        for name, (addr, scale, signed) in optional_regs.items():
            if name.endswith("_kwh"):
                continue
            try:
                values[name] = self._read_reg(addr, scale=scale, signed=signed)
            except SolarAdapterError:
                pass

        inverter_temp_c: float | None = None
        battery_temp_c: float | None = None
        gen_power = 0.0
        grid_connected = True
        active_faults: list[dict[str, str]] = []

        if self.profile == "solark_deye":
            pv_w = max(
                0.0,
                values.get("pv1_w", 0.0) + values.get("pv2_w", 0.0) + values.get("pv3_w", 0.0),
            )
            load_w = abs(values.get("load_w", 0.0))
            grid_w = values.get("grid_w", 0.0)
            batt_raw = values.get("batt_w", 0.0)
            is_charging = batt_raw < 0
            batt_w = abs(batt_raw)
            soc = max(0.0, min(100.0, values.get("soc", 0.0)))
            gen_power = max(0.0, values.get("gen_w", 0.0))
            if "dcdc_temp_raw" in values and values["dcdc_temp_raw"] > 0:
                t = round(values["dcdc_temp_raw"] - 100.0, 1)
                if -20.0 <= t <= 120.0:
                    inverter_temp_c = t
            if "batt_temp_raw" in values and values["batt_temp_raw"] > 0:
                t = round(values["batt_temp_raw"] - 100.0, 1)
                if -20.0 <= t <= 90.0:
                    battery_temp_c = t
            if "grid_hz" in values:
                grid_connected = values["grid_hz"] > 10.0 or abs(grid_w) > 5.0
            if any(k in values for k in ("fault_w1", "fault_w2", "fault_w3", "fault_w4")):
                active_faults = decode_solark_fault_words(
                    [
                        int(values.get("fault_w1", 0)),
                        int(values.get("fault_w2", 0)),
                        int(values.get("fault_w3", 0)),
                        int(values.get("fault_w4", 0)),
                    ]
                )
        elif self.profile == "victron":
            pv_w = max(0.0, values.get("pv_dc_w", 0.0) + values.get("pv_ac_w", 0.0))
            load_w = max(0.0, values.get("load_w", 0.0))
            grid_w = values.get("grid_w", 0.0)
            # Victron battery power: positive = charging, negative = discharging
            batt_raw = values.get("batt_w", 0.0)
            is_charging = batt_raw > 0
            batt_w = abs(batt_raw)
            soc = max(0.0, min(100.0, values.get("soc", 0.0)))
        else:
            # SunSpec / SolarEdge with scale factor exponent (10^sf)
            pv_sf = int(values.get("pv_sf", 0))
            pv_w = max(0.0, values.get("pv_w", 0.0) * (10.0**pv_sf))
            grid_sf = int(values.get("grid_sf", 0))
            grid_w = values.get("grid_w", 0.0) * (10.0**grid_sf)
            batt_raw = values.get("batt_w", 0.0)
            is_charging = batt_raw > 0 if self.profile == "solaredge" else batt_raw < 0
            batt_w = abs(batt_raw)
            soc = max(0.0, min(100.0, values.get("soc", 0.0)))
            if "load_w" in values:
                load_w = max(0.0, abs(values["load_w"]))
            else:
                signed_batt = -batt_w if is_charging else batt_w
                load_w = max(0.0, pv_w + grid_w + signed_batt)

        raw_meta: dict[str, Any] = {"profile": self.profile, "registers": values}
        if active_faults:
            raw_meta["active_faults"] = active_faults

        return PowerFlow(
            soc=round(soc, 1),
            pv_power=round(pv_w, 1),
            load_power=round(load_w, 1),
            battery_power=round(batt_w, 1),
            grid_power=round(grid_w, 1),
            is_charging=is_charging,
            grid_connected=grid_connected,
            generator_power=round(gen_power, 1),
            inverter_temp_c=inverter_temp_c,
            battery_temp_c=battery_temp_c,
            adapter=self.name,
            site_id=f"{self.host}:{self.port}",
            raw=raw_meta,
        )

    def get_energy_stats(self) -> EnergyStats:
        if not self._authenticated:
            self.authenticate()
        prof = _PROFILES[self.profile]
        regs = prof["registers"]
        opt_regs = prof.get("optional_registers", {})
        etoday = 0.0
        etotal = 0.0
        if "etoday_kwh" in regs:
            addr, scale, signed = regs["etoday_kwh"]
            etoday = round(self._read_reg(addr, scale=scale, signed=signed), 3)
        if "etotal_kwh" in regs:
            addr, scale, signed = regs["etotal_kwh"]
            etotal = round(self._read_reg(addr, scale=scale, signed=signed), 3)

        def _opt(key: str) -> float | None:
            if key not in opt_regs:
                return None
            addr, scale, signed = opt_regs[key]
            try:
                return round(self._read_reg(addr, scale=scale, signed=signed), 2)
            except SolarAdapterError:
                return None

        load_today = _opt("load_today_kwh")
        batt_chg = _opt("batt_chg_today_kwh")
        batt_dischg = _opt("batt_dischg_today_kwh")
        grid_imp = _opt("grid_import_today_kwh")
        grid_exp = _opt("grid_export_today_kwh")
        self_cons = (
            round(max(0.0, min(100.0, ((etoday - grid_exp) / etoday) * 100.0)), 1)
            if etoday > 0 and grid_exp is not None
            else None
        )
        return EnergyStats(
            etoday=etoday,
            etotal=etotal,
            load_today_kwh=load_today,
            battery_charge_today_kwh=batt_chg,
            battery_discharge_today_kwh=batt_dischg,
            grid_import_today_kwh=grid_imp,
            grid_export_today_kwh=grid_exp,
            self_consumption_pct=self_cons,
        )

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(
            adapter=self.name,
            display_name=self.display_name,
            site_id=f"{self.host}:{self.port}" if self.host else "modbus",
            site_name=str(
                self._get_cfg("site_name", "SOLAR_SITE_NAME", f"Modbus ({self.profile})")
            ),
            inverter_model=f"Modbus TCP ({self.profile})",
            battery_capacity_wh=self.battery_capacity_wh,
            safety_cutoff_pct=self.safety_cutoff_pct,
            connection_mode="local",
            capabilities=self.get_capabilities(),
        )
