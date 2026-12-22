"""Tests for the pure conversion/evaluation functions. Run: python -m unittest -v"""
import unittest

import water

CAL = dict(water.DEFAULT_CALIBRATION)
LIMITS = dict(water.DEFAULT_LIMITS)


def good_values(**overrides):
    values = {"temperature": 24.0, "ph": 7.2, "tds": 200.0, "turbidity": 5.0, "level_ok": True}
    values.update(overrides)
    return values


class Conversions(unittest.TestCase):
    def test_ph_neutral_at_v7(self):
        self.assertAlmostEqual(water.ph_from_voltage(2.5, CAL), 7.0)

    def test_ph_acid_is_higher_voltage_with_negative_slope(self):
        self.assertAlmostEqual(water.ph_from_voltage(3.04, CAL), 4.0, places=6)

    def test_ph_alkaline(self):
        self.assertAlmostEqual(water.ph_from_voltage(1.96, CAL), 10.0, places=6)

    def test_ph_zero_slope_is_none(self):
        self.assertIsNone(water.ph_from_voltage(2.5, {**CAL, "ph_slope": 0}))

    def test_tds_known_value(self):
        # 0.5 V at 25 C -> 190.70 ppm with the published cubic
        self.assertAlmostEqual(water.tds_from_voltage(0.5, 25.0, CAL), 190.70375, places=3)

    def test_tds_zero_in_air(self):
        self.assertEqual(water.tds_from_voltage(0.0, 25.0, CAL), 0.0)

    def test_tds_temperature_compensation_lowers_hot_reading(self):
        hot = water.tds_from_voltage(0.5, 35.0, CAL)
        cold = water.tds_from_voltage(0.5, 25.0, CAL)
        self.assertLess(hot, cold)

    def test_tds_missing_temperature_assumes_25c(self):
        self.assertAlmostEqual(water.tds_from_voltage(0.5, None, CAL),
                               water.tds_from_voltage(0.5, 25.0, CAL))

    def test_tds_factor_scales(self):
        scaled = water.tds_from_voltage(0.5, 25.0, {**CAL, "tds_factor": 1.5})
        self.assertAlmostEqual(scaled, 190.70375 * 1.5, places=3)

    def test_turbidity_clear_water_is_zero(self):
        self.assertEqual(water.turbidity_ntu(4.2, CAL), 0.0)

    def test_turbidity_brighter_than_clear_clamps_to_zero(self):
        self.assertEqual(water.turbidity_ntu(4.5, CAL), 0.0)

    def test_turbidity_dark_is_maximum(self):
        self.assertEqual(water.turbidity_ntu(2.5, CAL), water.TURB_MAX_NTU)
        self.assertEqual(water.turbidity_ntu(1.0, CAL), water.TURB_MAX_NTU)

    def test_turbidity_midpoint(self):
        self.assertAlmostEqual(water.turbidity_ntu(3.35, CAL), 1500.0, places=3)

    def test_turbidity_bad_calibration_returns_none(self):
        self.assertIsNone(water.turbidity_ntu(4.0, {**CAL, "turb_clear_v": 2.55}))


class Faults(unittest.TestCase):
    RAW = {"t": 24.0, "ph_v": 2.5, "tds_v": 0.5, "turb_v": 4.2}

    def test_healthy(self):
        self.assertEqual(water.detect_faults(self.RAW), set())

    def test_missing_temperature(self):
        self.assertEqual(water.detect_faults({**self.RAW, "t": None}), {"temperature"})

    def test_ph_stuck_at_rail(self):
        self.assertIn("ph", water.detect_faults({**self.RAW, "ph_v": 0.0}))
        self.assertIn("ph", water.detect_faults({**self.RAW, "ph_v": 5.0}))

    def test_tds_zero_volts_is_not_a_fault(self):
        self.assertNotIn("tds", water.detect_faults({**self.RAW, "tds_v": 0.0}))

    def test_turbidity_unplugged(self):
        self.assertIn("turbidity", water.detect_faults({**self.RAW, "turb_v": 0.0}))


class Evaluation(unittest.TestCase):
    def test_all_ok(self):
        states = water.evaluate_states(good_values(), LIMITS, set())
        self.assertEqual(set(states.values()), {"ok"})
        self.assertEqual(water.overall(states), "ok")

    def test_ph_too_high_is_alarm(self):
        states = water.evaluate_states(good_values(ph=9.1), LIMITS, set())
        self.assertEqual(states["ph"], "alarm")
        self.assertEqual(water.overall(states), "alarm")

    def test_ph_too_low_is_alarm(self):
        self.assertEqual(water.evaluate_states(good_values(ph=5.9), LIMITS, set())["ph"], "alarm")

    def test_limit_values_are_inside(self):
        states = water.evaluate_states(good_values(ph=6.5, tds=500.0), LIMITS, set())
        self.assertEqual(states["ph"], "ok")
        self.assertEqual(states["tds"], "ok")

    def test_fault_takes_precedence_over_value_check(self):
        states = water.evaluate_states(good_values(ph=None), LIMITS, {"ph"})
        self.assertEqual(states["ph"], "fault")
        self.assertEqual(water.overall(states), "fault")

    def test_alarm_outranks_fault(self):
        states = water.evaluate_states(good_values(tds=900.0, temperature=None), LIMITS, {"temperature"})
        self.assertEqual(water.overall(states), "alarm")

    def test_low_water_level_is_alarm(self):
        states = water.evaluate_states(good_values(level_ok=False), LIMITS, set())
        self.assertEqual(states["level"], "alarm")

    def test_temperature_band(self):
        self.assertEqual(water.evaluate_states(good_values(temperature=40), LIMITS, set())["temperature"], "alarm")
        self.assertEqual(water.evaluate_states(good_values(temperature=5), LIMITS, set())["temperature"], "alarm")


if __name__ == "__main__":
    unittest.main()
