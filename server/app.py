"""Water Quality Monitor - web GUI and API.

Run (from the server/ folder):
    python app.py                       # real Arduino on USB (auto-detects the port)
    WQ_SIM=1 python app.py              # simulated sensor, no hardware needed

Open http://127.0.0.1:5000

Settings (environment variables):
    WQ_PORT          serial port, 'auto' (default) or e.g. COM3 / /dev/ttyUSB0
    WQ_BAUD          115200
    WQ_SIM           1 = simulated data;  WQ_SIM_SCENARIO = normal | events
    WQ_HOST          127.0.0.1 (default). Anything else REQUIRES WQ_PASSWORD
    WQ_HTTP_PORT     5000
    WQ_PASSWORD      enables HTTP basic auth (user: admin)
    WQ_DB            path of the SQLite file
    WQ_STORE_INTERVAL  seconds between stored readings (default 10)
    WQ_RETENTION_DAYS  history kept (default 30)
"""
import csv
import hmac
import io
import math
import os
import sys

from flask import Flask, Response, jsonify, render_template, request

from monitor import CalibrationError, Monitor, SettingsError
from reader import SerialReader, SimulatedReader
from store import Store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_CHART_POINTS = 500
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        DB=os.environ.get("WQ_DB", os.path.join(BASE_DIR, "water_quality.db")),
        PASSWORD=os.environ.get("WQ_PASSWORD", ""),
        STORE_INTERVAL=float(os.environ.get("WQ_STORE_INTERVAL", "10")),
        RETENTION_DAYS=int(os.environ.get("WQ_RETENTION_DAYS", "30")),
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    if test_config:
        app.config.update(test_config)

    store = Store(app.config["DB"])
    store.prune(app.config["RETENTION_DAYS"])
    monitor = Monitor(store, app.config["STORE_INTERVAL"], app.config["RETENTION_DAYS"])
    app.extensions["store"] = store
    app.extensions["monitor"] = monitor

    # ------------------------------------------------------------ security
    @app.before_request
    def require_password():
        password = app.config.get("PASSWORD")
        if not password:
            return None
        auth = request.authorization
        if (auth and auth.username == "admin"
                and hmac.compare_digest((auth.password or "").encode(), password.encode())):
            return None
        return Response("Login required", 401,
                        {"WWW-Authenticate": 'Basic realm="Water quality monitor"'})

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'")
        return resp

    def json_body():
        """State-changing requests must be JSON. Cross-site forms cannot send that."""
        if not request.is_json:
            return None, (jsonify(error="Content-Type must be application/json"), 415)
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return None, (jsonify(error="Body must be a JSON object"), 400)
        return data, None

    # --------------------------------------------------------------- pages
    @app.get("/")
    def index():
        return render_template("index.html", page="dashboard")

    @app.get("/settings")
    def settings():
        return render_template("settings.html", page="settings")

    # ---------------------------------------------------------------- data
    @app.get("/api/latest")
    def api_latest():
        return jsonify(monitor.snapshot())

    @app.get("/api/history")
    def api_history():
        minutes = clamp(request.args.get("minutes", 60, type=int), 1, 30 * 24 * 60)
        rows = store.history(minutes)
        step = max(1, math.ceil(len(rows) / MAX_CHART_POINTS))
        return jsonify(minutes=minutes, points=rows[::step])

    @app.get("/api/alerts")
    def api_alerts():
        limit = clamp(request.args.get("limit", 50, type=int), 1, 500)
        return jsonify(alerts=store.alerts(limit))

    @app.get("/export.csv")
    def export_csv():
        minutes = clamp(request.args.get("minutes", 1440, type=int), 1, 30 * 24 * 60)
        rows = store.history(minutes)
        header = ["time_utc", "temperature_c", "ph", "tds_ppm", "turbidity_ntu",
                  "level_ok", "status"]

        def generate():
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(header)
            for row in rows:
                writer.writerow([row["ts"], row["temperature"], row["ph"], row["tds"],
                                 row["turbidity"], row["level_ok"], row["status"]])
                if buf.tell() > 65536:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate(0)
            yield buf.getvalue()

        return Response(generate(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=water_quality.csv"})

    # ------------------------------------------------- settings + calibration
    @app.get("/api/settings")
    def api_settings():
        return jsonify(limits=monitor.limits, calibration=monitor.calibration)

    @app.post("/api/settings")
    def api_settings_update():
        data, error = json_body()
        if error:
            return error
        try:
            limits = monitor.update_limits(data.get("limits"))
        except SettingsError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(limits=limits)

    @app.post("/api/calibrate/ph")
    def api_cal_ph():
        data, error = json_body()
        if error:
            return error
        try:
            return jsonify(calibration=monitor.calibrate_ph(data.get("point")))
        except CalibrationError as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/api/calibrate/tds")
    def api_cal_tds():
        data, error = json_body()
        if error:
            return error
        try:
            return jsonify(calibration=monitor.calibrate_tds(data.get("known_ppm")))
        except CalibrationError as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/api/calibrate/turbidity")
    def api_cal_turbidity():
        _data, error = json_body()
        if error:
            return error
        try:
            return jsonify(calibration=monitor.calibrate_turbidity())
        except CalibrationError as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/api/calibrate/reset")
    def api_cal_reset():
        _data, error = json_body()
        if error:
            return error
        return jsonify(calibration=monitor.reset_calibration())

    return app


def build_reader(monitor):
    if os.environ.get("WQ_SIM", "0") == "1":
        return SimulatedReader(monitor, scenario=os.environ.get("WQ_SIM_SCENARIO", "normal"))
    return SerialReader(monitor, port=os.environ.get("WQ_PORT", "auto"),
                        baud=int(os.environ.get("WQ_BAUD", "115200")))


def main():
    host = os.environ.get("WQ_HOST", "127.0.0.1")
    port = int(os.environ.get("WQ_HTTP_PORT", "5000"))
    if host not in LOOPBACK and not os.environ.get("WQ_PASSWORD"):
        sys.exit("Refusing to listen on %s without a password. Set WQ_PASSWORD "
                 "(and preferably put the server behind HTTPS)." % host)
    app = create_app()
    build_reader(app.extensions["monitor"]).start()
    app.run(host=host, port=port, threaded=True, debug=False)


if __name__ == "__main__":
    main()
