"""Pure conversion and evaluation functions (no I/O, easy to test).

The Arduino sends raw sensor VOLTAGES. Everything here turns them into
engineering units and decides whether a value is OK, in ALARM or a sensor FAULT.

These are hobby-grade sensors: the numbers are approximate and must be
calibrated. Do not use them to certify water as safe to drink.
"""

# Example limits only. Choose limits that match YOUR use (aquarium, aquaculture,
# garden, drinking-water pre-screening ...).
DEFAULT_LIMITS = {
    "ph_min": 6.5,
    "ph_max": 8.5,
    "tds_max": 500.0,      # ppm
    "turb_max": 50.0,      # NTU (hobby sensors cannot resolve small values)
    "temp_min": 10.0,      # deg C
    "temp_max": 35.0,
}

DEFAULT_CALIBRATION = {
    "ph_v7": 2.50,         # sensor voltage in pH 7.00 buffer
    "ph_slope": -0.18,     # volts per pH unit (negative on most 5 V pH boards)
    "tds_factor": 1.0,     # multiplier found with a TDS standard solution
    "turb_clear_v": 4.20,  # sensor voltage in clear water
}

TURB_MAX_NTU = 3000.0
TURB_DARK_V = 2.5          # approximate voltage in very dirty water

# parameter -> (key of minimum limit, key of maximum limit)
PARAM_LIMIT_KEYS = {
    "ph": ("ph_min", "ph_max"),
    "tds": (None, "tds_max"),
    "turbidity": (None, "turb_max"),
    "temperature": ("temp_min", "temp_max"),
}

LABELS = {
    "ph": "pH",
    "tds": "TDS",
    "turbidity": "Turbidity",
    "temperature": "Temperature",
    "level": "Water level",
}
UNITS = {"ph": "", "tds": " ppm", "turbidity": " NTU", "temperature": " °C", "level": ""}


def ph_from_voltage(v, cal):
    """Two-point linear pH: pH = 7 + (V - V7) / slope."""
    slope = cal["ph_slope"]
    if slope == 0:
        return None
    return 7.0 + (v - cal["ph_v7"]) / slope


def tds_from_voltage(v, temp_c, cal):
    """TDS in ppm from the probe voltage, with temperature compensation.

    Uses the widely published cubic for analog TDS probes (0.5 conversion
    factor from EC to ppm). `tds_factor` corrects it against a standard solution.
    """
    t = 25.0 if temp_c is None else temp_c
    compensation = 1.0 + 0.02 * (t - 25.0)
    cv = v / compensation
    ppm = (133.42 * cv ** 3 - 255.86 * cv ** 2 + 857.39 * cv) * 0.5
    return max(0.0, ppm * cal["tds_factor"])


def turbidity_ntu(v, cal):
    """Approximate turbidity: linear between clear water and a dark reference.

    This is a coarse estimate for a hobby sensor, useful for trends and for
    'clear / cloudy / dirty', not for lab-grade NTU.
    """
    clear = cal["turb_clear_v"]
    span = clear - TURB_DARK_V
    if span <= 0.1:
        return None
    ntu = (clear - v) * TURB_MAX_NTU / span
    return min(TURB_MAX_NTU, max(0.0, ntu))


def detect_faults(raw):
    """Basic plausibility checks. Returns the set of parameters that look broken."""
    faults = set()
    t = raw.get("t")
    if t is None or t <= -100 or t >= 125:
        faults.add("temperature")
    if not 0.05 <= raw["ph_v"] <= 4.95:
        faults.add("ph")
    if raw["tds_v"] > 4.95:                 # 0 V is normal for a probe in air
        faults.add("tds")
    if not 0.05 <= raw["turb_v"] <= 4.95:
        faults.add("turbidity")
    return faults


def evaluate_states(values, limits, faults):
    """Return {param: 'ok' | 'alarm' | 'fault'} for every monitored parameter."""
    states = {}
    for param, (lo_key, hi_key) in PARAM_LIMIT_KEYS.items():
        v = values.get(param)
        if param in faults or v is None:
            states[param] = "fault"
            continue
        lo = limits.get(lo_key) if lo_key else None
        hi = limits.get(hi_key) if hi_key else None
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            states[param] = "alarm"
        else:
            states[param] = "ok"
    states["level"] = "ok" if values.get("level_ok") else "alarm"
    return states


def overall(states):
    """Worst state wins: alarm > fault > ok."""
    found = set(states.values())
    if "alarm" in found:
        return "alarm"
    if "fault" in found:
        return "fault"
    return "ok"
