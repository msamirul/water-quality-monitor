# Water Quality Monitor (Arduino + Python web dashboard)

An Arduino UNO measures **pH, TDS, turbidity, temperature and (optionally) water level**. A Python/Flask server reads the data over USB, converts and calibrates it, raises alarms, stores the history in SQLite and serves a live web dashboard.

> **Not a certified instrument.** This is an educational prototype built with hobby-grade sensors. Readings are approximate, drift over time and must be calibrated. Do not use it to decide whether water is safe to drink.

> **Status:** the Python server is covered by 77 automated tests and was run end to end (simulated sensor, real serial protocol over a pseudo-terminal, browser check of the pages). The Arduino sketch has **not** been tested on real hardware yet. Issues and pull requests are welcome.

## Features
- Live dashboard: five reading cards with OK / ALARM / FAULT badges, history charts (15 min to 7 days), alert list, CSV download
- Settings page: alarm limits and guided **calibration from the browser**. No re-flashing is needed because the Arduino sends raw voltages
- Alarm debounce (3 consecutive readings) so a single noisy sample does not trigger an alert
- Sensor-fault detection (missing temperature probe, signal stuck at 0 V or 5 V) reported separately from alarms
- Local indication on the Arduino: green LED, red LED, buzzer with a 10-minute mute button, and a "no link to server" blink pattern
- Simulation mode, so you can try the whole GUI **without any hardware**
- Auto-detects the Arduino's serial port and reconnects if the cable is unplugged
- Binds to localhost by default and refuses to listen on the network without a password

## How it works
```text
 pH / TDS / turbidity / DS18B20 / float switch
                    |
              Arduino UNO  --LED, buzzer, mute button
                    |   USB serial, 115200 baud
                    |   -> one JSON line every 2 s (raw voltages)
                    |   <- one status character: 0 OK, 1 fault, 2 alarm
                    v
        Python server (Flask + SQLite)
        convert, calibrate, debounce, alert, store
                    |
                    v
          Web dashboard (browser)
```
Example line from the Arduino:
```json
{"v":1,"t":24.50,"ph_v":2.503,"tds_v":0.512,"turb_v":4.198,"lvl":1}
```

## Repository layout
```text
firmware/water_node/water_node.ino   Arduino sketch
server/app.py                        Flask app, API, entry point
server/monitor.py                    ingest, debounce, alerts, calibration, settings
server/water.py                      voltage to pH / ppm / NTU, fault and limit checks
server/reader.py                     USB serial reader and simulated sensor
server/store.py                      SQLite storage
server/templates/, server/static/    dashboard and settings pages (no external CDN needed)
server/test_*.py                     tests
```

## Components
| No. | Component | Notes / search keyword | Qty |
|-----|-----------|------------------------|-----|
| 1 | Arduino UNO R3 (or compatible) + USB cable | The USB cable also carries the data | 1 |
| 2 | Analog pH sensor kit | `pH sensor module BNC probe PH-4502C` (5 V board, `Po` output) | 1 |
| 3 | Analog TDS sensor | `Gravity analog TDS sensor` (3.3-5.5 V, analog output) | 1 |
| 4 | Turbidity sensor with analog module | `Arduino turbidity sensor module` (analog output) | 1 |
| 5 | Waterproof temperature sensor | `DS18B20 waterproof` | 1 |
| 6 | 4.7 kohm resistor | DS18B20 data pull-up (skip if your DS18B20 module already has one) | 1 |
| 7 | Green and red LEDs + 220 ohm resistors | Status indicators | 1 + 1 + 2 |
| 8 | Active buzzer (5 V) | Use a transistor/module if it draws more than ~20 mA | 1 |
| 9 | Push button | Buzzer mute | 1 |
| 10 | Float switch (optional) | Low-water-level input | 1 |
| 11 | pH buffer solutions | pH 4.00 and 7.00 (and 10.00 if possible) | 1 set |
| 12 | TDS standard solution | For example 342 ppm | 1 |
| 13 | Breadboard, jumper wires, waterproof enclosure for the Arduino | Keep the electronics dry | 1 set |

These are search terms, not verified product listings. Check each module's supply voltage, output range and pinout before ordering.

## Wiring
| Arduino pin | Connected to |
|-------------|--------------|
| 5V / GND | pH board, TDS sensor, turbidity module, buzzer, DS18B20 (VCC / GND) |
| A0 | pH board `Po` output |
| A1 | TDS sensor analog output |
| A2 | Turbidity module analog output |
| D2 | DS18B20 data (+ 4.7 kohm pull-up to 5 V) |
| D3 | Float switch to GND (internal pull-up), optional |
| D4 | Green LED through 220 ohm resistor |
| D5 | Red LED through 220 ohm resistor |
| D6 | Buzzer (through a driver if needed) |
| D7 | Mute button to GND (internal pull-up) |

Notes:
- **pH board offset:** with the probe input shorted (BNC centre to outer), turn the offset potentiometer until `Po` reads about 2.5 V. The calibration page then fine-tunes it.
- **Cross-talk:** a pH probe and a TDS probe in the same water can disturb each other and make readings noisy. If you see this, measure them in turn, or use a separate vessel for each during calibration.
- **Reference voltage:** if the Arduino is powered by USB its "5 V" is often 4.7-4.9 V. Measure it and set `ADC_REF_V` in the sketch.
- Use low-voltage parts only. Never put mains-powered equipment in the water, and keep the Arduino, wiring and USB connector out of splash range.

## Setup

### 1. Try it without hardware
```bash
cd server
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
WQ_SIM=1 WQ_SIM_SCENARIO=events python app.py          # Windows (PowerShell): $env:WQ_SIM="1"; python app.py
```
Open http://127.0.0.1:5000. With the `events` scenario the simulated water turns cloudy and the pH rises about every 3 minutes, so you can watch alarms and alerts appear.

### 2. Flash the Arduino
1. Install the Arduino IDE and the libraries `OneWire` and `DallasTemperature`.
2. Open `firmware/water_node/water_node.ino`, check `ADC_REF_V` and `USE_LEVEL_SWITCH`, select **Arduino Uno** and upload.
3. Open the Serial Monitor at 115200 baud. You should see one JSON line every 2 seconds. **Close the Serial Monitor before starting the server**, because only one program can use the port.

### 3. Run with the real sensor
```bash
cd server
python app.py                      # auto-detects the Arduino
# or choose the port yourself:
WQ_PORT=/dev/ttyUSB0 python app.py   # Windows: $env:WQ_PORT="COM3"
```

## Calibration (Settings page)
Sensors are only as good as their calibration. Wait about a minute after changing solutions, until the live voltage on the page stops moving. The server refuses to capture a reading that is still drifting.

1. **pH:** rinse the probe, put it in pH 7 and press *Capture pH 7*. Rinse, put it in pH 4 (or 10) and press the matching button. This sets the offset and slope.
2. **TDS:** put the probe in a standard solution, enter its ppm value and press *Capture TDS*.
3. **Turbidity:** submerge the sensor in clean, clear water and press *Capture clear water*.

Calibration is stored in the database and survives restarts. Recalibrate regularly, and replace pH probes that become slow or whose slope drifts out of range.

## Alarm limits
Defaults are examples only: pH 6.5-8.5, TDS up to 500 ppm, turbidity up to 50 NTU, temperature 10-35 °C. Set limits for your own use on the Settings page. The turbidity sensor is coarse: it cannot resolve small values, so treat its number as "clear / cloudy / dirty".

| State | Meaning | Arduino |
|-------|---------|---------|
| OK | everything inside its limits | green LED |
| ALARM | a value is outside its limits, or the water level is low | red LED + beeping buzzer (button mutes 10 min) |
| FAULT | a sensor reading is missing or implausible | red LED blinking fast |
| no link | no status from the server for 15 s | red LED blinking slowly |

The Arduino cannot judge limits by itself (it only sends raw voltages), so alarms depend on the server running. The slow blink tells you when it is not.

## Configuration (environment variables)
| Variable | Default | Meaning |
|----------|---------|---------|
| `WQ_PORT` | `auto` | serial port, for example `COM3` or `/dev/ttyUSB0` |
| `WQ_BAUD` | `115200` | must match the sketch |
| `WQ_SIM` | `0` | `1` = simulated sensor |
| `WQ_SIM_SCENARIO` | `normal` | `normal` or `events` |
| `WQ_HOST` | `127.0.0.1` | listen address. Anything else **requires** `WQ_PASSWORD` |
| `WQ_HTTP_PORT` | `5000` | web port |
| `WQ_PASSWORD` | empty | enables HTTP basic auth (user `admin`) |
| `WQ_DB` | `server/water_quality.db` | SQLite file |
| `WQ_STORE_INTERVAL` | `10` | seconds between stored readings (state changes are always stored) |
| `WQ_RETENTION_DAYS` | `30` | how long history is kept |

## API
| Method and path | Purpose |
|-----------------|---------|
| `GET /api/latest` | newest values, states, voltages, link status |
| `GET /api/history?minutes=60` | history for the charts (downsampled to 500 points) |
| `GET /api/alerts?limit=50` | alert log |
| `GET /export.csv?minutes=1440` | CSV download |
| `GET /api/settings`, `POST /api/settings` | limits |
| `POST /api/calibrate/ph`, `/tds`, `/turbidity`, `/reset` | calibration |

State-changing requests must be `application/json`, which a cross-site HTML form cannot send.

## Security notes
- The dashboard listens on `127.0.0.1` only. To open it from a phone on your network set `WQ_HOST=0.0.0.0` **and** a strong `WQ_PASSWORD`. The server refuses to start otherwise.
- Basic auth sends the password in clear text over HTTP. For anything beyond a trusted home or lab network, put the server behind an HTTPS reverse proxy or a VPN.
- Pages use a strict content-security policy and contain no inline scripts or external resources, so the dashboard also works offline.
- `flask`'s built-in server is a development server. Use a production WSGI server for anything long-lived.

## Tests
```bash
cd server
python -m unittest -v
```
They cover unit conversions, fault detection, limit evaluation, alarm debounce and alerts, calibration (including unstable and nonsense inputs), settings validation, the serial line parser, the HTTP API, CSV export and password protection.

## Known limitations
- Hobby sensors: pH probes drift and need frequent calibration, the TDS value is an estimate from conductivity, and the turbidity value is approximate.
- Only one Arduino per server instance.
- No push notifications (email, SMS or Telegram) yet.
- Firmware not yet validated on hardware.

## Roadmap
Telegram/email alerts, an I2C LCD on the Arduino, ESP32 version with built-in Wi-Fi (MQTT), several nodes per server, dosing pump control with independent safety limits.

## License
MIT. See [LICENSE](LICENSE).
