"""Tests for the Monitor (ingest, debounce, alerts, calibration, settings) and the readers."""
import unittest

import water
from monitor import CalibrationError, Monitor, SettingsError
from reader import SerialReader, SimulatedReader
from store import Store


def raw(ph_v=2.5, tds_v=0.5, turb_v=4.2, t=24.0, lvl=1):
    return {"v": 1, "t": t, "ph_v": ph_v, "tds_v": tds_v, "turb_v": turb_v, "lvl": lvl}


PH_9_V = 2.5 - 0.18 * 2        # pH 9.0 with default calibration


class MonitorBase(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.mon = Monitor(self.store, store_interval_s=0)
        self.addCleanup(self.store.close)

    def feed(self, n, **kwargs):
        for _ in range(n):
            self.mon.ingest(raw(**kwargs))


class Ingest(MonitorBase):
    def test_valid_reading_sets_latest(self):
        snap = self.mon.ingest(raw())
        self.assertAlmostEqual(snap["values"]["ph"], 7.0)
        self.assertEqual(snap["status"], "ok")
        self.assertTrue(self.mon.snapshot()["has_data"])

    def test_snapshot_before_any_data(self):
        snap = self.mon.snapshot()
        self.assertFalse(snap["has_data"])
        self.assertTrue(snap["stale"])

    def test_invalid_readings_rejected_and_counted(self):
        bad = [raw(ph_v="x"), raw(ph_v=9), raw(ph_v=-1), {"t": 20}, "junk", None,
               raw(lvl=5), raw(t="warm"), raw(ph_v=float("nan")), raw(ph_v=True)]
        for item in bad:
            self.assertIsNone(self.mon.ingest(item), item)
        self.assertEqual(self.mon.bad_lines, len(bad))
        self.assertFalse(self.mon.snapshot()["has_data"])

    def test_null_temperature_is_accepted_as_fault(self):
        snap = self.mon.ingest(raw(t=None))
        self.assertIsNone(snap["values"]["temperature"])

    def test_readings_are_stored_and_returned_in_history(self):
        self.feed(3)
        rows = self.store.history(60)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["status"], "ok")

    def test_storage_interval_limits_writes(self):
        mon = Monitor(Store(":memory:"), store_interval_s=3600)
        self.addCleanup(mon.store.close)
        for _ in range(5):
            mon.ingest(raw())
        self.assertEqual(len(mon.store.history(60)), 1)

    def test_status_change_is_always_stored(self):
        mon = Monitor(Store(":memory:"), store_interval_s=3600)
        self.addCleanup(mon.store.close)
        for _ in range(5):
            mon.ingest(raw())
        for _ in range(3):
            mon.ingest(raw(ph_v=PH_9_V))
        self.assertEqual(len(mon.store.history(60)), 2)


class DebounceAndAlerts(MonitorBase):
    def test_alarm_needs_three_consecutive_readings(self):
        self.feed(2, ph_v=PH_9_V)
        self.assertEqual(self.mon.snapshot()["status"], "ok")
        self.feed(1, ph_v=PH_9_V)
        snap = self.mon.snapshot()
        self.assertEqual(snap["status"], "alarm")
        self.assertEqual(snap["states"]["ph"], "alarm")

    def test_single_glitch_is_ignored(self):
        self.feed(2, ph_v=PH_9_V)
        self.feed(1)
        self.feed(2, ph_v=PH_9_V)
        self.assertEqual(self.mon.snapshot()["status"], "ok")
        self.assertEqual(self.store.alerts(), [])

    def test_alarm_creates_one_alert_and_recovery_another(self):
        self.feed(6, ph_v=PH_9_V)
        alerts = self.store.alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["level"], "alarm")
        self.assertIn("above the maximum", alerts[0]["message"])
        self.feed(3)
        alerts = self.store.alerts()
        self.assertEqual(len(alerts), 2)
        self.assertEqual(alerts[0]["level"], "info")
        self.assertEqual(self.mon.snapshot()["status"], "ok")

    def test_sensor_fault_status_and_alert(self):
        self.feed(3, t=None)
        self.assertEqual(self.mon.snapshot()["status"], "fault")
        self.assertEqual(self.store.alerts()[0]["level"], "fault")

    def test_low_water_level_alarm(self):
        self.feed(3, lvl=0)
        snap = self.mon.snapshot()
        self.assertEqual(snap["states"]["level"], "alarm")
        self.assertEqual(snap["status"], "alarm")
        self.assertEqual(self.store.alerts()[0]["message"], "Water level is low")

    def test_device_command_follows_status(self):
        self.assertIsNone(self.mon.device_command())
        self.feed(1)
        self.assertEqual(self.mon.device_command(), "0")
        self.feed(3, ph_v=PH_9_V)
        self.assertEqual(self.mon.device_command(), "2")

    def test_device_command_fault(self):
        self.feed(3, t=None)
        self.assertEqual(self.mon.device_command(), "1")


class Calibration(MonitorBase):
    def test_ph_two_point(self):
        self.feed(6, ph_v=2.48)
        self.mon.calibrate_ph(7)
        self.assertAlmostEqual(self.mon.calibration["ph_v7"], 2.48)
        self.feed(10, ph_v=3.02)
        cal = self.mon.calibrate_ph(4)
        self.assertAlmostEqual(cal["ph_slope"], -0.18, places=4)
        self.feed(1, ph_v=3.02)
        self.assertAlmostEqual(self.mon.snapshot()["values"]["ph"], 4.0, places=2)

    def test_ph_calibration_is_persisted(self):
        self.feed(6, ph_v=2.48)
        self.mon.calibrate_ph(7)
        again = Monitor(self.store)
        self.assertAlmostEqual(again.calibration["ph_v7"], 2.48)

    def test_not_enough_samples(self):
        self.feed(2)
        with self.assertRaises(CalibrationError):
            self.mon.calibrate_ph(7)

    def test_unstable_reading_rejected(self):
        for v in (2.4, 2.6, 2.4, 2.6, 2.4, 2.6):
            self.mon.ingest(raw(ph_v=v))
        with self.assertRaises(CalibrationError):
            self.mon.calibrate_ph(7)

    def test_bad_slope_rejected(self):
        self.feed(10, ph_v=2.5)
        self.mon.calibrate_ph(7)
        with self.assertRaises(CalibrationError):      # pH 4 buffer reads the same as pH 7
            self.mon.calibrate_ph(4)

    def test_invalid_buffer(self):
        self.feed(6)
        with self.assertRaises(CalibrationError):
            self.mon.calibrate_ph(8)

    def test_tds_factor(self):
        self.feed(6, tds_v=0.5, t=25.0)
        cal = self.mon.calibrate_tds(200)
        self.assertAlmostEqual(cal["tds_factor"], 200 / 190.70375, places=3)
        self.feed(1, tds_v=0.5, t=25.0)
        self.assertAlmostEqual(self.mon.snapshot()["values"]["tds"], 200.0, places=1)

    def test_tds_rejects_probe_in_air(self):
        self.feed(6, tds_v=0.0)
        with self.assertRaises(CalibrationError):
            self.mon.calibrate_tds(342)

    def test_tds_rejects_bad_known_value(self):
        self.feed(6)
        for bad in (None, "342", 5, 99999, True):
            with self.assertRaises(CalibrationError):
                self.mon.calibrate_tds(bad)

    def test_turbidity_clear_point(self):
        self.feed(6, turb_v=4.05)
        self.mon.calibrate_turbidity()
        self.feed(1, turb_v=4.05)
        self.assertEqual(self.mon.snapshot()["values"]["turbidity"], 0.0)

    def test_turbidity_rejects_unplugged_sensor(self):
        self.feed(6, turb_v=0.4)
        with self.assertRaises(CalibrationError):
            self.mon.calibrate_turbidity()

    def test_reset(self):
        self.feed(6, ph_v=2.48)
        self.mon.calibrate_ph(7)
        self.assertEqual(self.mon.reset_calibration()["ph_v7"], water.DEFAULT_CALIBRATION["ph_v7"])


class Settings(MonitorBase):
    def test_update_and_persist(self):
        self.mon.update_limits({"ph_max": 8.0, "tds_max": 300})
        self.assertEqual(self.mon.limits["ph_max"], 8.0)
        self.assertEqual(Monitor(self.store).limits["tds_max"], 300.0)

    def test_new_limits_apply_to_next_readings(self):
        self.mon.update_limits({"ph_max": 6.9})
        self.feed(3)                                    # pH 7.0 is now too high
        self.assertEqual(self.mon.snapshot()["states"]["ph"], "alarm")

    def test_invalid_updates(self):
        bad = [{"ph_min": 9, "ph_max": 7}, {"ph_max": 20}, {"tds_max": 0}, {"turb_max": -1},
               {"temp_min": 50, "temp_max": 10}, {"bogus": 1}, {"ph_max": "high"}, {"ph_max": True},
               {}, None]
        for item in bad:
            with self.assertRaises(SettingsError, msg=str(item)):
                self.mon.update_limits(item)
        self.assertEqual(self.mon.limits, water.DEFAULT_LIMITS)


class Readers(MonitorBase):
    def test_serial_line_parsing(self):
        reader = SerialReader(self.mon)
        self.assertIsNone(reader.handle_line(b"# water-quality-node ready\r\n"))
        self.assertIsNone(reader.handle_line(b"\xff\xfe garbage\n"))
        self.assertIsNone(reader.handle_line(b'{"v":1, broken\n'))
        self.assertEqual(self.mon.bad_lines, 1)
        line = b'{"v":1,"t":24.50,"ph_v":2.503,"tds_v":0.512,"turb_v":4.198,"lvl":1}\r\n'
        snap = reader.handle_line(line)
        self.assertEqual(snap["status"], "ok")
        self.assertAlmostEqual(snap["values"]["temperature"], 24.5)

    def test_serial_null_temperature(self):
        reader = SerialReader(self.mon)
        snap = reader.handle_line(b'{"v":1,"t":null,"ph_v":2.5,"tds_v":0.5,"turb_v":4.2,"lvl":1}\n')
        self.assertIsNone(snap["values"]["temperature"])

    def test_simulated_samples_are_valid_and_healthy(self):
        sim = SimulatedReader(self.mon, seed=1)
        for second in range(0, 200, 2):
            self.assertIsNotNone(self.mon.ingest(sim.sample(second)))
        self.assertEqual(self.mon.snapshot()["status"], "ok")

    def test_simulated_event_raises_alarm(self):
        sim = SimulatedReader(self.mon, scenario="events", seed=1)
        for second in range(100, 112, 2):
            self.mon.ingest(sim.sample(second))
        self.assertEqual(self.mon.snapshot()["status"], "alarm")


if __name__ == "__main__":
    unittest.main()
