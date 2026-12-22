"""Core logic: turn raw Arduino readings into values, states, alerts and history."""
import threading
import time
from collections import deque
from datetime import datetime, timezone

import water

CONFIRM_READINGS = 3        # consecutive readings needed before a state change counts
CAL_WINDOW = 10             # recent samples kept for calibration
CAL_MIN_SAMPLES = 5
CAL_MAX_SPAN_V = 0.05       # readings must be this steady (volts) to calibrate
STALE_AFTER_S = 10          # no new reading for this long = stale
PRUNE_EVERY_S = 6 * 3600


class CalibrationError(ValueError):
    pass


class SettingsError(ValueError):
    pass


def utc_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


class Monitor:
    def __init__(self, store, store_interval_s=10.0, retention_days=30):
        self.store = store
        self.store_interval_s = store_interval_s
        self.retention_days = retention_days
        self._lock = threading.RLock()
        self._latest = None
        self._latest_mono = None
        self._window = deque(maxlen=CAL_WINDOW)
        self._confirmed = {}
        self._pending = {}
        self._last_store_mono = None
        self._last_status = None
        self._last_prune_mono = time.monotonic()
        self.bad_lines = 0
        self.link = {"state": "disconnected", "detail": "Waiting for the Arduino"}
        self.limits = {**water.DEFAULT_LIMITS, **store.get_setting("limits", {})}
        self.calibration = {**water.DEFAULT_CALIBRATION, **store.get_setting("calibration", {})}

    # ------------------------------------------------------------ link state
    def set_link(self, state, detail=""):
        with self._lock:
            self.link = {"state": state, "detail": detail}

    # ---------------------------------------------------------------- ingest
    @staticmethod
    def _parse(raw):
        if not isinstance(raw, dict):
            raise ValueError("reading must be a JSON object")

        def num(key, lo, hi, optional=False):
            v = raw.get(key)
            if v is None and optional:
                return None
            if not _is_number(v) or not lo <= v <= hi:
                raise ValueError(f"invalid {key}")
            return float(v)

        lvl = raw.get("lvl", 1)
        if lvl not in (0, 1):
            raise ValueError("invalid lvl")
        return {
            "t": num("t", -200, 200, optional=True),
            "ph_v": num("ph_v", 0, 5.5),
            "tds_v": num("tds_v", 0, 5.5),
            "turb_v": num("turb_v", 0, 5.5),
            "lvl": int(lvl),
        }

    def ingest(self, raw):
        """Process one reading from the Arduino. Returns the latest snapshot, or None if rejected."""
        try:
            r = self._parse(raw)
        except ValueError:
            with self._lock:
                self.bad_lines += 1
            return None

        with self._lock:
            cal = self.calibration
            faults = water.detect_faults(r)
            temp = None if "temperature" in faults else r["t"]
            values = {
                "temperature": temp,
                "ph": None if "ph" in faults else water.ph_from_voltage(r["ph_v"], cal),
                "tds": None if "tds" in faults else water.tds_from_voltage(r["tds_v"], temp, cal),
                "turbidity": (None if "turbidity" in faults
                              else water.turbidity_ntu(r["turb_v"], cal)),
                "level_ok": bool(r["lvl"]),
            }

            changes = self._debounce(water.evaluate_states(values, self.limits, faults))
            states = dict(self._confirmed)
            status = water.overall(states)
            ts = utc_iso()

            self._window.append({"ph_v": r["ph_v"], "tds_v": r["tds_v"],
                                 "turb_v": r["turb_v"], "t": temp})
            self._latest = {
                "ts": ts,
                "values": values,
                "voltages": {"ph_v": r["ph_v"], "tds_v": r["tds_v"], "turb_v": r["turb_v"]},
                "states": states,
                "status": status,
            }
            self._latest_mono = time.monotonic()

            for param, _old, new in changes:
                level = "info" if new == "ok" else new
                self.store.add_alert(ts, param, level, values.get(param),
                                     self._describe(param, new, values))
            self._maybe_store(ts, values, status)
            return self._latest

    def _debounce(self, raw_states):
        changes = []
        for param, state in raw_states.items():
            current = self._confirmed.get(param, "ok")
            if state == current:
                self._pending.pop(param, None)
                self._confirmed[param] = current
                continue
            pending_state, count = self._pending.get(param, (None, 0))
            count = count + 1 if pending_state == state else 1
            if count >= CONFIRM_READINGS:
                self._confirmed[param] = state
                self._pending.pop(param, None)
                changes.append((param, current, state))
            else:
                self._pending[param] = (state, count)
                self._confirmed.setdefault(param, current)
        return changes

    def _describe(self, param, state, values):
        label = water.LABELS[param]
        if state == "ok":
            return f"{label} is back within limits"
        if param == "level":
            return "Water level is low"
        if state == "fault":
            return f"{label} sensor fault (reading missing or out of range)"
        v = values[param]
        unit = water.UNITS[param]
        lo_key, hi_key = water.PARAM_LIMIT_KEYS[param]
        lo = self.limits.get(lo_key) if lo_key else None
        if lo is not None and v < lo:
            return f"{label} {v:.2f}{unit} is below the minimum {lo:g}{unit}"
        return f"{label} {v:.2f}{unit} is above the maximum {self.limits[hi_key]:g}{unit}"

    def _maybe_store(self, ts, values, status):
        now = time.monotonic()
        due = (self._last_store_mono is None
               or now - self._last_store_mono >= self.store_interval_s
               or status != self._last_status)
        if due:
            self.store.add_reading(ts, values, status)
            self._last_store_mono = now
            self._last_status = status
        if now - self._last_prune_mono >= PRUNE_EVERY_S:
            self.store.prune(self.retention_days)
            self._last_prune_mono = now

    # ----------------------------------------------------------------- reads
    def snapshot(self):
        with self._lock:
            if self._latest is None:
                return {"has_data": False, "stale": True, "age_s": None,
                        "link": dict(self.link), "limits": dict(self.limits),
                        "bad_lines": self.bad_lines}
            age = time.monotonic() - self._latest_mono
            return {**self._latest, "has_data": True, "stale": age > STALE_AFTER_S,
                    "age_s": round(age, 1), "link": dict(self.link),
                    "limits": dict(self.limits), "bad_lines": self.bad_lines}

    def device_command(self):
        """Character to send back to the Arduino, or None when there is no fresh data."""
        with self._lock:
            if self._latest is None or time.monotonic() - self._latest_mono > STALE_AFTER_S:
                return None
            return {"ok": "0", "fault": "1", "alarm": "2"}[self._latest["status"]]

    # ----------------------------------------------------------- calibration
    def _stable_mean(self, key):
        with self._lock:
            vals = [w[key] for w in self._window if w[key] is not None]
        if len(vals) < CAL_MIN_SAMPLES:
            raise CalibrationError("Not enough readings yet. Wait a few seconds and try again.")
        if max(vals) - min(vals) > CAL_MAX_SPAN_V:
            raise CalibrationError("The reading is not stable yet. Keep the probe still in the "
                                   "solution, wait a minute and try again.")
        return sum(vals) / len(vals)

    def _save_calibration(self, changes):
        with self._lock:
            self.calibration = {**self.calibration, **changes}
            self.store.set_setting("calibration", self.calibration)
            return dict(self.calibration)

    def calibrate_ph(self, point):
        if point not in (4, 7, 10):
            raise CalibrationError("Buffer must be pH 4, 7 or 10.")
        v = self._stable_mean("ph_v")
        if point == 7:
            return self._save_calibration({"ph_v7": round(v, 4)})
        slope = (v - self.calibration["ph_v7"]) / (point - 7)
        if not 0.05 <= abs(slope) <= 0.5:
            raise CalibrationError(
                f"Slope {slope:.3f} V/pH is outside the expected range. Capture pH 7 first, "
                "then check the probe and the buffer solution.")
        return self._save_calibration({"ph_slope": round(slope, 4)})

    def calibrate_tds(self, known_ppm):
        if not _is_number(known_ppm) or not 10 <= known_ppm <= 10000:
            raise CalibrationError("Known TDS must be a number between 10 and 10000 ppm.")
        v = self._stable_mean("tds_v")
        with self._lock:
            temps = [w["t"] for w in self._window if w["t"] is not None]
        temp = sum(temps) / len(temps) if temps else None
        measured = water.tds_from_voltage(v, temp, {"tds_factor": 1.0})
        if measured < 5:
            raise CalibrationError("Measured TDS is almost zero. Is the probe in the solution?")
        factor = known_ppm / measured
        if not 0.2 <= factor <= 5:
            raise CalibrationError(f"Correction factor {factor:.2f} is out of range. "
                                   "Check the probe and the standard solution.")
        return self._save_calibration({"tds_factor": round(factor, 4)})

    def calibrate_turbidity(self):
        v = self._stable_mean("turb_v")
        if not 3.0 <= v <= 4.9:
            raise CalibrationError(f"Clear-water voltage {v:.2f} V is outside 3.0-4.9 V. "
                                   "Check that the sensor is submerged in clean water.")
        return self._save_calibration({"turb_clear_v": round(v, 4)})

    def reset_calibration(self):
        return self._save_calibration(dict(water.DEFAULT_CALIBRATION))

    # -------------------------------------------------------------- settings
    def update_limits(self, new):
        if not isinstance(new, dict) or not new:
            raise SettingsError("No limits supplied.")
        merged = dict(self.limits)
        for key, value in new.items():
            if key not in water.DEFAULT_LIMITS:
                raise SettingsError(f"Unknown limit: {key}")
            if not _is_number(value):
                raise SettingsError(f"{key} must be a number.")
            merged[key] = float(value)
        if not (0 <= merged["ph_min"] < merged["ph_max"] <= 14):
            raise SettingsError("pH limits must satisfy 0 <= min < max <= 14.")
        if not (-20 <= merged["temp_min"] < merged["temp_max"] <= 100):
            raise SettingsError("Temperature limits must satisfy -20 <= min < max <= 100.")
        if merged["tds_max"] <= 0 or merged["turb_max"] <= 0:
            raise SettingsError("TDS and turbidity limits must be greater than 0.")
        with self._lock:
            self.limits = merged
            self.store.set_setting("limits", merged)
            return dict(self.limits)
