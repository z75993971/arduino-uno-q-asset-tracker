# -*- coding: utf-8 -*-
"""资产追踪主程序（MPU / Python 侧）。"""

import copy
import json
import math
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from arduino.app_utils import App
    _HAS_APP = True
except Exception:
    _HAS_APP = False

    class _App:
        @staticmethod
        def run(user_loop=None):
            print("[main] 本地调试模式：未检测到 App Lab，启用本地循环")
            while True:
                if user_loop:
                    user_loop()

    App = _App()

import cloud
import geolocate
import motion
import sensors

BASE = os.path.dirname(os.path.abspath(__file__))
BRICKS = os.path.abspath(os.path.join(BASE, "..", "bricks"))
if BRICKS not in sys.path:
    sys.path.insert(0, BRICKS)
try:
    from wifi_bt_proxy import available as brick_available, scan_wifi as brick_scan_wifi
except Exception:
    def brick_available(): return False
    def brick_scan_wifi(): return []

CONFIG_PATH = os.path.join(BASE, "config.json")
HISTORY_PATH = os.path.join(BASE, "data", "history.json")
HISTORY_MAX = 5000
_lock = threading.Lock()
_latest = {}
_history = []
_last_location = None
_sim_lat, _sim_lon = 22.5333, 113.9300
_cycle = 0
_last_config_poll = 0


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[main] 读取 config.json 失败: {e}")
        return {}


def _deep_merge(base, update):
    result = copy.deepcopy(base)
    for key, value in (update or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _merge_allowed(base, update):
    allowed = {"report", "motion", "thresholds", "battery", "offline_queue"}
    result = copy.deepcopy(base)
    for key, value in (update or {}).items():
        if key in allowed:
            result[key] = _deep_merge(result.get(key, {}), value) if isinstance(value, dict) else copy.deepcopy(value)
    return result


def load_history():
    global _history
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            _history = json.load(f)
    except Exception:
        _history = []


def save_history():
    with _lock:
        history = list(_history[-HISTORY_MAX:])
    try:
        os.makedirs(os.path.dirname(HISTORY_PATH), exist_ok=True)
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False)
    except Exception as e:
        print(f"[main] 历史保存失败: {e}")


def _sim_location():
    global _sim_lat, _sim_lon
    t = time.time()
    _sim_lat += math.sin(t / 45.0) * 0.00003
    _sim_lon += math.cos(t / 37.0) * 0.00004
    return {"lat": round(_sim_lat, 6), "lon": round(_sim_lon, 6), "accuracy": 25.0, "source": "sim", "address": "模拟位置（调试用）"}


def do_locate(cfg):
    global _last_location
    try:
        aps = brick_scan_wifi()
        if aps:
            loc = geolocate.locate(aps, cfg, timeout=10)
            if loc:
                _last_location = loc
    except Exception as e:
        print(f"[main] 定位失败: {e}")
    return _last_location


_cfg = load_config()
_detector = motion.MotionDetector(_cfg.get("motion", {}))
_reporter = cloud.CloudReporter(_cfg)


def poll_remote_config():
    global _cfg, _detector, _last_config_poll
    remote_cfg = _cfg.get("remote_config", {})
    if not remote_cfg.get("enabled", True):
        return
    poll_interval = max(1, int(remote_cfg.get("poll_interval_sec", 60)))
    if time.time() - _last_config_poll < poll_interval:
        return
    _last_config_poll = time.time()
    result = _reporter.fetch_remote_config()
    if not result or not result.get("pending"):
        return
    version = result.get("target_version")
    try:
        _cfg = _merge_allowed(_cfg, result.get("config", {}))
        _detector = motion.MotionDetector(_cfg.get("motion", {}))
        _reporter.max_outbox = int(_cfg.get("offline_queue", {}).get("max_items", 5000))
        _reporter.ack_remote_config(version, True, "设备端已应用")
        print(f"[main] 已应用远程配置 version={version}")
    except Exception as e:
        print(f"[main] 应用远程配置失败: {e}")
        _reporter.ack_remote_config(version, False, str(e))


def report_tick():
    global _cycle
    _cycle += 1
    poll_remote_config()
    imu, env, gps = sensors.read_imu(), sensors.read_env(), sensors.read_gps()
    result = _detector.update(imu)
    battery = sensors.read_battery(_cfg, result.get("state"))
    loc = gps or (do_locate(_cfg) if brick_available() and _cycle % int(_cfg.get("report", {}).get("locate_every_n", 2)) == 0 else None)
    if loc is None and _cfg.get("simulate", {}).get("location", True):
        loc = _sim_location()
    telemetry = {"event_id": str(uuid.uuid4()), "device_id": _cfg.get("device", {}).get("id", "unknown"), "device_name": _cfg.get("device", {}).get("name", ""), "ts": int(time.time() * 1000), "location": loc,
        "env": {k: env.get(k) for k in ("temp", "humidity", "pressure")}, "imu": {k: imu.get(k) for k in ("ax", "ay", "az")}, "motion": result, "power": battery, "sensors": sensors.sensors_present()}
    with _lock:
        _latest.update(telemetry)
        _history.append({"event_id": telemetry["event_id"], "ts": telemetry["ts"], "lat": loc.get("lat") if loc else None, "lon": loc.get("lon") if loc else None, "temp": env.get("temp"), "humidity": env.get("humidity"), "pressure": env.get("pressure"), "battery_pct": battery.get("battery_pct"), "state": result.get("state")})
        if len(_history) > HISTORY_MAX:
            del _history[:-HISTORY_MAX]
    _reporter.publish(telemetry)
    if _cycle % 10 == 0:
        save_history()
    time.sleep(int(_cfg.get("report", {}).get("interval_sec", 30)))


INDEX_PATH = os.path.join(BASE, "static", "index.html")


class Handler(BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/live":
            with _lock: value = copy.deepcopy(_latest)
            self._json(value); return
        if self.path.startswith("/api/history"):
            with _lock: value = copy.deepcopy(_history)
            self._json(value); return
        if self.path == "/api/info":
            self._json({"device": _cfg.get("device", {}), "sensors": sensors.sensors_present(), "provider": _cfg.get("provider"), "report": _cfg.get("report", {}), "thresholds": _cfg.get("thresholds", {})}); return
        if self.path == "/" or self.path.startswith("/?"):
            try:
                with open(INDEX_PATH, "rb") as f: data = f.read()
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
            except Exception as e: self._json({"error": str(e)}, 500)
            return
        self._json({"error": "not found"}, 404)

    def log_message(self, *a): pass


def start_web():
    ThreadingHTTPServer(("0.0.0.0", int(_cfg.get("port", 8080))), Handler).serve_forever()


def main():
    sensors.begin(); load_history(); threading.Thread(target=start_web, daemon=True).start(); print(f"[main] 资产追踪启动 device={_cfg.get('device', {}).get('id')}"); App.run(user_loop=report_tick)


if __name__ == "__main__": main()
