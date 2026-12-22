"""Feeds readings into the Monitor: from the Arduino over USB serial, or simulated."""
import json
import math
import random
import threading
import time

HEARTBEAT_S = 2.0


def find_port():
    """Pick the first serial port that looks like an Arduino."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return None
    keywords = ("arduino", "ch340", "ch341", "usb serial", "ftdi", "cp210", "wch")
    for port in list_ports.comports():
        text = f"{port.description} {port.manufacturer or ''} {port.hwid}".lower()
        if any(k in text for k in keywords):
            return port.device
    return None


class BaseReader(threading.Thread):
    def __init__(self, monitor):
        super().__init__(daemon=True)
        self.monitor = monitor
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()


class SerialReader(BaseReader):
    def __init__(self, monitor, port="auto", baud=115200):
        super().__init__(monitor)
        self.port = port
        self.baud = baud

    def handle_line(self, line):
        """Parse one line from the Arduino. Boot messages and junk are ignored."""
        text = line.decode("utf-8", errors="ignore").strip()
        if not text.startswith("{"):
            return None
        try:
            raw = json.loads(text)
        except ValueError:
            self.monitor.bad_lines += 1
            return None
        return self.monitor.ingest(raw)

    def run(self):
        try:
            import serial
        except ImportError:
            self.monitor.set_link("error", "pyserial is not installed (pip install pyserial)")
            return

        while not self._halt.is_set():
            port = find_port() if self.port == "auto" else self.port
            if not port:
                self.monitor.set_link("disconnected",
                                      "No Arduino found. Plug it in or set WQ_PORT.")
                self._halt.wait(3)
                continue
            try:
                with serial.Serial(port, self.baud, timeout=1) as ser:
                    self._halt.wait(2)               # the UNO resets when the port opens
                    ser.reset_input_buffer()
                    self.monitor.set_link("connected", port)
                    last_heartbeat = 0.0
                    while not self._halt.is_set():
                        line = ser.readline()
                        if line:
                            self.handle_line(line)
                        now = time.monotonic()
                        if now - last_heartbeat >= HEARTBEAT_S:
                            command = self.monitor.device_command()
                            if command:
                                ser.write(command.encode("ascii"))
                            last_heartbeat = now
            except (serial.SerialException, OSError) as exc:
                self.monitor.set_link("disconnected", f"{port}: {exc}")
                self._halt.wait(3)


class SimulatedReader(BaseReader):
    """Fake sensor node so the GUI can be tried without any hardware.

    Scenarios: 'normal' (small drift) or 'events' (every 3 minutes the water goes
    cloudy and the pH rises for ~40 s, which raises alarms and alerts).
    """

    def __init__(self, monitor, interval=2.0, scenario="normal", seed=None):
        super().__init__(monitor)
        self.interval = interval
        self.scenario = scenario
        self.rng = random.Random(seed)

    def sample(self, elapsed):
        r = self.rng
        event = self.scenario == "events" and 100 <= (elapsed % 180) < 140
        ph = 7.4 + 0.15 * math.sin(elapsed / 40) + r.gauss(0, 0.02) + (1.6 if event else 0)
        return {
            "v": 1,
            "t": round(24.5 + math.sin(elapsed / 120) + r.gauss(0, 0.05), 2),
            "ph_v": round(2.5 - 0.18 * (ph - 7.0), 3),          # inverse of the default calibration
            "tds_v": round(0.50 + 0.02 * math.sin(elapsed / 55) + r.gauss(0, 0.002), 3),
            "turb_v": round(4.195 + r.gauss(0, 0.003) - (0.5 if event else 0), 3),
            "lvl": 1,
        }

    def run(self):
        self.monitor.set_link("simulated", "Simulated data (no Arduino connected)")
        start = time.monotonic()
        while not self._halt.is_set():
            self.monitor.ingest(self.sample(time.monotonic() - start))
            self._halt.wait(self.interval)
