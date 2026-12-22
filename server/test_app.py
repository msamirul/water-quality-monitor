"""HTTP API tests. Run: python -m unittest -v"""
import base64
import unittest

import app as appmod


def raw(ph_v=2.5, tds_v=0.5, turb_v=4.2, t=24.0, lvl=1):
    return {"v": 1, "t": t, "ph_v": ph_v, "tds_v": tds_v, "turb_v": turb_v, "lvl": lvl}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.app = appmod.create_app({"TESTING": True, "DB": ":memory:", "STORE_INTERVAL": 0,
                                      "PASSWORD": ""})
        self.client = self.app.test_client()
        self.monitor = self.app.extensions["monitor"]
        self.addCleanup(self.app.extensions["store"].close)

    def feed(self, n, **kwargs):
        for _ in range(n):
            self.monitor.ingest(raw(**kwargs))

    # pages and data
    def test_pages_render(self):
        for path in ("/", "/settings"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn(b"Water Quality Monitor", response.data)

    def test_static_files_served(self):
        for name in ("style.css", "common.js", "dashboard.js", "settings.js"):
            response = self.client.get("/static/" + name)
            self.assertEqual(response.status_code, 200, name)
            response.close()

    def test_latest_without_data(self):
        data = self.client.get("/api/latest").get_json()
        self.assertFalse(data["has_data"])
        self.assertIn("limits", data)

    def test_latest_with_data(self):
        self.feed(1)
        data = self.client.get("/api/latest").get_json()
        self.assertTrue(data["has_data"])
        self.assertFalse(data["stale"])
        self.assertAlmostEqual(data["values"]["ph"], 7.0)
        self.assertEqual(data["status"], "ok")

    def test_history_and_downsampling(self):
        self.feed(5)
        data = self.client.get("/api/history?minutes=60").get_json()
        self.assertEqual(len(data["points"]), 5)
        self.assertEqual(self.client.get("/api/history?minutes=abc").status_code, 200)

    def test_alerts_endpoint(self):
        self.feed(3, ph_v=2.14)
        alerts = self.client.get("/api/alerts").get_json()["alerts"]
        self.assertEqual(alerts[0]["parameter"], "ph")

    def test_csv_export(self):
        self.feed(2)
        response = self.client.get("/export.csv?minutes=60")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/csv")
        lines = response.get_data(as_text=True).strip().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("time_utc,temperature_c,ph"))

    # settings and calibration
    def test_settings_roundtrip(self):
        response = self.client.post("/api/settings", json={"limits": {"ph_max": 8.0}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/settings").get_json()["limits"]["ph_max"], 8.0)

    def test_settings_validation_error(self):
        response = self.client.post("/api/settings", json={"limits": {"ph_min": 9, "ph_max": 7}})
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.get_json())

    def test_post_requires_json_content_type(self):
        for path in ("/api/settings", "/api/calibrate/ph", "/api/calibrate/tds",
                     "/api/calibrate/turbidity", "/api/calibrate/reset"):
            response = self.client.post(path, data="limits=1",
                                        content_type="application/x-www-form-urlencoded")
            self.assertEqual(response.status_code, 415, path)

    def test_post_rejects_non_object_json(self):
        response = self.client.post("/api/settings", json=[1, 2])
        self.assertEqual(response.status_code, 400)

    def test_calibrate_ph_endpoint(self):
        self.feed(6, ph_v=2.48)
        response = self.client.post("/api/calibrate/ph", json={"point": 7})
        self.assertEqual(response.status_code, 200)
        self.assertAlmostEqual(response.get_json()["calibration"]["ph_v7"], 2.48)

    def test_calibrate_error_is_400_with_message(self):
        response = self.client.post("/api/calibrate/ph", json={"point": 7})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Not enough readings", response.get_json()["error"])

    def test_calibrate_tds_and_turbidity_and_reset(self):
        self.feed(6, tds_v=0.5, turb_v=4.1)
        self.assertEqual(self.client.post("/api/calibrate/tds", json={"known_ppm": 200}).status_code, 200)
        self.assertEqual(self.client.post("/api/calibrate/turbidity", json={}).status_code, 200)
        reset = self.client.post("/api/calibrate/reset", json={}).get_json()["calibration"]
        self.assertEqual(reset["tds_factor"], 1.0)

    # security
    def test_security_headers(self):
        response = self.client.get("/")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")

    def test_templates_use_no_inline_scripts_or_styles(self):
        for path in ("/", "/settings"):
            html = self.client.get(path).get_data(as_text=True)
            self.assertNotIn("<style", html)
            self.assertNotIn("style=", html)
            self.assertNotIn("onclick", html)
            self.assertNotRegex(html, r"<script(?![^>]*src=)")

    def test_password_protection(self):
        protected = appmod.create_app({"TESTING": True, "DB": ":memory:", "PASSWORD": "s3cret"})
        self.addCleanup(protected.extensions["store"].close)
        client = protected.test_client()
        self.assertEqual(client.get("/").status_code, 401)
        self.assertEqual(client.get("/api/latest").status_code, 401)
        self.assertEqual(client.post("/api/settings", json={"limits": {"ph_max": 8}}).status_code, 401)

        def header(user, password):
            token = base64.b64encode(f"{user}:{password}".encode()).decode()
            return {"Authorization": "Basic " + token}

        self.assertEqual(client.get("/", headers=header("admin", "wrong")).status_code, 401)
        self.assertEqual(client.get("/", headers=header("root", "s3cret")).status_code, 401)
        self.assertEqual(client.get("/", headers=header("admin", "s3cret")).status_code, 200)


if __name__ == "__main__":
    unittest.main()
