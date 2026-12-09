# Solar System Adapters Guide

Solar Monitor normalizes every home solar and battery system behind a single interface (`BaseSolarAdapter`), so monitoring, forecasting, alerting, dashboards, CLI commands, and MCP tools work identically across brands.

## Adapter Selection & Auto-Detection

Set `SOLAR_ADAPTER` in `.env` (or pass `--adapter <name>` on the CLI / `adapter="<name>"` in MCP tools):

```bash
SOLAR_ADAPTER=solark     # solark | enphase | solaredge | tesla | fronius | modbus | homeassistant | mqtt | demo
```

If `SOLAR_ADAPTER` is omitted, Solar Monitor inspects your environment variables in order (`SOLARK_*`, `ENPHASE_*`, `SOLAREDGE_*`, `TESLA_*`, `FRONIUS_*`, `MODBUS_*`, `HA_*`, `MQTT_*`) and falls back to `demo` when no hardware credentials are present.

## Verification Status & Community Hardware Fixtures

| Adapter | Status | How to Help Verify |
|---------|--------|--------------------|
| `solark` | ✅ Live Hardware Verified | Verified on a live off-grid Sol-Ark 9kW Hybrid plant |
| `demo` | ✅ Verified | Automated CI physics & stateful control suite |
| `mqtt` | 🧪 Real Mosquitto CI + Loopback Verified | Run `solar-monitor capture-fixture --adapter mqtt` against SolarAssistant / Venus OS |
| `modbus` | 🧪 Wire-Protocol Loopback Verified | Run `solar-monitor capture-fixture --adapter modbus` against your local gateway |
| `enphase`, `solaredge`, `tesla`, `fronius`, `homeassistant` | ⏳ Spec / Mock Verified | Beta testers wanted! Run `solar-monitor capture-fixture --adapter <name> --include-history` (strips all PII/tokens/IPs/SNs automatically) and attach to GitHub Issues |

---

## 1. Sol-Ark (`solark`) — *also Deye & Sunsynk*

- **Aliases:** `sol-ark`, `mysolark`, `deye`, `sunsynk`
- **API:** MySolArk Cloud REST API (`https://api.solarkcloud.com`)
- **Capabilities:** Real-time power flow, energy totals, 5-minute historical backfill, remote backup reserve & operating mode control (requires `SOLARK_INVERTER_SN`).

```env
SOLAR_ADAPTER=solark
SOLARK_USERNAME=you@example.com
SOLARK_PASSWORD=your_password
SOLARK_PLANT_ID=123456
# Optional: enables remote inverter setting writes
SOLARK_INVERTER_SN=2301012345
```

Find your plant ID in your MySolArk dashboard URL: `https://www.mysolark.com/plants/overview/{PLANT_ID}/2`.

---

## 2. Enphase (`enphase`)

- **Aliases:** `envoy`, `enlighten`
- **APIs:** Local IQ Gateway (Envoy) over LAN **or** Enlighten Cloud API v4 (`https://api.enphaseenergy.com/api/v4`)
- **Capabilities:** Real-time power flow, energy totals, cloud historical telemetry.

### Local IQ Gateway Mode (Recommended — zero cloud rate limits)

```env
SOLAR_ADAPTER=enphase
ENPHASE_LOCAL_HOST=envoy.local
ENPHASE_LOCAL_TOKEN=your_envoy_jwt_token
ENPHASE_VERIFY_SSL=false
```

### Enlighten Cloud API v4 Mode

```env
SOLAR_ADAPTER=enphase
ENPHASE_API_KEY=your_developer_api_key
ENPHASE_ACCESS_TOKEN=your_oauth_access_token
ENPHASE_SYSTEM_ID=1234567
```

---

## 3. SolarEdge (`solaredge`)

- **Aliases:** `solar-edge`
- **API:** SolarEdge Monitoring Cloud API (`https://monitoringapi.solaredge.com`)
- **Capabilities:** Real-time power flow (with automatic kW→W scaling and Energy Bank storage telemetry), overview totals, 15-minute historical power backfill.

```env
SOLAR_ADAPTER=solaredge
SOLAREDGE_API_KEY=your_site_api_key
SOLAREDGE_SITE_ID=1234567
```

Generate an API key in the SolarEdge Monitoring Portal under **Admin → Site Access → API Access**.

---

## 4. Tesla Powerwall & Solar (`tesla`)

- **Aliases:** `powerwall`, `tesla-powerwall`
- **APIs:** Tesla Fleet Cloud API (`https://fleet-api.prd.na.vn.cloud.tesla.com`) **or** Local Powerwall Gateway LAN API
- **Capabilities:** Real-time power flow, calendar energy/power history, and remote backup reserve (`backup_reserve_percent`) + operating mode (`self_consumption`, `backup`, `autonomous`) control in Cloud mode.

### Cloud Fleet API Mode (Supports Remote Control)

```env
SOLAR_ADAPTER=tesla
TESLA_ACCESS_TOKEN=your_oauth2_bearer_token
TESLA_SITE_ID=22521234567890
```

### Local Powerwall Gateway Mode

```env
SOLAR_ADAPTER=tesla
TESLA_GATEWAY_IP=192.168.1.50
TESLA_GATEWAY_EMAIL=you@example.com
TESLA_GATEWAY_PASSWORD=last5_of_gateway_serial
TESLA_VERIFY_SSL=false
```

---

## 5. Fronius (`fronius`)

- **Aliases:** `gen24`, `solarweb`
- **APIs:** Local Fronius Solar API v1 (GEN24 Plus, Symo, Primo + BYD Battery-Box) **or** Fronius Solar.web Query API (`swqapi`)
- **Capabilities:** Zero-auth local LAN polling, local archive backfill, and Solar.web cloud polling.

### Local Solar API v1 Mode (Recommended — zero auth)

```env
SOLAR_ADAPTER=fronius
FRONIUS_HOST=192.168.1.100
```

### Solar.web Cloud Mode

```env
SOLAR_ADAPTER=fronius
FRONIUS_ACCESS_KEY_ID=your_access_key_id
FRONIUS_ACCESS_KEY_VALUE=your_access_key_value
FRONIUS_PV_SYSTEM_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
```

---

## 6. Direct Modbus TCP / SunSpec (`modbus`) — *Sol-Ark, Deye, Sunsynk, SolarEdge, Victron, SMA, Fronius*

- **Aliases:** `sunspec`, `modbus-tcp`, `rs485-gateway`
- **Protocol:** Direct local LAN Modbus TCP (FC03 Holding Registers, zero cloud & zero extra Python dependencies)
- **Profiles:** `solark_deye`, `sunspec` (Standard SunSpec 101/103 + Model 124 storage), `solaredge`, `victron` (Venus OS / Cerbo GX)
- **Capabilities:** Sub-second local LAN power flow & daily/total energy telemetry with zero rate limits.

```env
SOLAR_ADAPTER=modbus
MODBUS_HOST=192.168.1.50
MODBUS_PORT=502
MODBUS_UNIT_ID=1
MODBUS_PROFILE=solark_deye   # solark_deye | sunspec | solaredge | victron
```

---

## 7. Home Assistant Local Bridge (`homeassistant`) — *Any HA Solar Integration*

- **Aliases:** `ha`, `hass`
- **API:** Home Assistant local REST API (`http://homeassistant.local:8123/api`)
- **Capabilities:** Bridges any Home Assistant solar/battery integration (Predbat, EMHASS, SolarAssistant HA, Sunsynk, etc.) with automatic kW→W & Wh→kWh scaling and 5-minute historical backfill via `/api/history/period`.

```env
SOLAR_ADAPTER=homeassistant
HA_URL=http://homeassistant.local:8123
HA_TOKEN=your_long_lived_access_token
HA_ENTITY_SOC=sensor.battery_soc
HA_ENTITY_PV_POWER=sensor.solar_power
HA_ENTITY_LOAD_POWER=sensor.load_power
HA_ENTITY_BATTERY_POWER=sensor.battery_power
HA_ENTITY_GRID_POWER=sensor.grid_power
```

---

## 8. Local MQTT Bridge (`mqtt`) — *SolarAssistant, Monitor My Solar, Venus OS*

- **Aliases:** `solarassistant`, `solar-assistant`, `monitor-my-solar`
- **Protocol:** Pure-Python local MQTT v3.1.1 client subscribing to retained telemetry topics (zero extra dependencies)
- **Capabilities:** Instant local telemetry from SolarAssistant Raspberry Pi bridges, Monitor My Solar dongles, or Victron Venus OS MQTT brokers.

```env
SOLAR_ADAPTER=mqtt
MQTT_HOST=192.168.1.60
MQTT_PORT=1883
MQTT_USERNAME=solar
MQTT_PASSWORD=secret
MQTT_PREFIX=solar_assistant
```

---

## 9. Built-in Demo Simulator (`demo`)

- **Aliases:** `mock`, `simulator`, `sim`
- **Capabilities:** Full physics-based diurnal PV & load simulation, 5-minute historical backfill synthesis, stateful backup reserve & operating mode control. Zero credentials required.

```env
SOLAR_ADAPTER=demo
DEMO_SCENARIO=normal     # normal | cloudy | low_battery | outage_risk | charging
DEMO_PEAK_PV_W=6500
```

---

## Writing a Custom Adapter Plugin

You can package a third-party adapter (e.g., SMA, Growatt, Victron, EG4, Home Assistant, Modbus) and register it automatically via Python entry points:

```python
from solar_monitor.adapters.base import BaseSolarAdapter
from solar_monitor.models import AdapterCapabilities, EnergyStats, PowerFlow, SystemInfo

class MyInverterAdapter(BaseSolarAdapter):
    name = "myinverter"
    display_name = "My Inverter"
    manufacturer = "Acme Solar"
    capabilities = AdapterCapabilities(realtime_flow=True, energy_stats=True, local_api=True)

    def authenticate(self) -> None:
        self._authenticated = True

    def get_power_flow(self) -> PowerFlow:
        return PowerFlow(soc=80.0, pv_power=3200, load_power=900, battery_power=2300, grid_power=0, is_charging=True, adapter=self.name)

    def get_energy_stats(self) -> EnergyStats:
        return EnergyStats(etoday=18.4, etotal=4210.0)

    def get_system_info(self) -> SystemInfo:
        return SystemInfo(adapter=self.name, display_name=self.display_name, site_id="home-1", capabilities=self.capabilities)
```

Register it in your plugin's `pyproject.toml`:

```toml
[project.entry-points."solar_monitor.adapters"]
myinverter = "my_solar_plugin:MyInverterAdapter"
```

Or register at runtime with `solar_monitor.adapters.register_adapter("myinverter", MyInverterAdapter)`.
