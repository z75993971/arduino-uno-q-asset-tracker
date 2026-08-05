# -*- coding: utf-8 -*-
"""设备端传感器采集与无硬件模拟。"""

import json
import math
import os
import random
import tempfile
import time

try:
    from arduino.app_utils import Bridge
    _HAS_BRIDGE = True
except Exception:
    _HAS_BRIDGE = False

    class _Bridge:
        @staticmethod
        def begin():
            pass

        @staticmethod
        def call(name, *a):
            print(f"[stub] Bridge.call({name})")
            return None

    Bridge = _Bridge()

BASE = os.path.dirname(os.path.abspath(__file__))
BATTERY_STATE_PATH = os.path.join(BASE, "data", "battery_state.json")
_battery_state = None


def begin():
    """初始化 Bridge（本地调试时为空操作）。"""
    if _HAS_BRIDGE:
        Bridge.begin()


def read_imu():
    """读取三轴加速度和三轴角速度。"""
    if _HAS_BRIDGE:
        try:
            return Bridge.call("get_imu") or {}
        except Exception as e:
            print(f"[sensors] get_imu 失败: {e}")
            return {}
    t = time.time()
    moving = (int(t) // 10) % 2 == 0
    az = 1.0 + random.uniform(-0.04, 0.04)
    ax = random.uniform(-0.04, 0.04)
    ay = random.uniform(-0.04, 0.04)
    if moving:
        ax += math.sin(t * 4) * 0.6
        ay += math.cos(t * 3) * 0.5
    return {"ax": round(ax, 3), "ay": round(ay, 3), "az": round(az, 3),
            "gx": round(random.uniform(-20, 20), 2),
            "gy": round(random.uniform(-20, 20), 2),
            "gz": round(random.uniform(-20, 20), 2), "ts": int(t * 1000)}


def read_env():
    """读取温度、湿度和气压。"""
    if _HAS_BRIDGE:
        try:
            return Bridge.call("get_env") or {}
        except Exception as e:
            print(f"[sensors] get_env 失败: {e}")
            return {}
    t = time.time()
    return {"temp": round(5.0 + math.sin(t / 60.0) * 1.5, 2),
            "humidity": round(60.0 + math.sin(t / 90.0) * 8.0, 1),
            "pressure": round(1013.0 + math.sin(t / 120.0) * 3.0, 1),
            "ts": int(t * 1000)}


def read_gps():
    """读取 GPS；没有 GPS 时返回 None。"""
    if _HAS_BRIDGE:
        try:
            return Bridge.call("get_gps")
        except Exception:
            return None
    return None


def _atomic_write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".battery-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _load_battery(cfg):
    battery = (cfg or {}).get("battery", {})
    default = {"battery_pct": float(battery.get("initial_pct", 100.0)),
               "last_ts": time.time(), "charging": bool(battery.get("charging", False))}
    try:
        with open(BATTERY_STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
        default.update(state)
    except Exception:
        pass
    return default


def read_battery(cfg=None, motion_state="静止"):
    """按真实经过时间模拟电量，并将状态原子持久化到 data/battery_state.json。"""
    global _battery_state
    cfg = cfg or {}
    battery = cfg.get("battery", {})
    if _battery_state is None:
        _battery_state = _load_battery(cfg)
    now = time.time()
    elapsed = max(0.0, now - float(_battery_state.get("last_ts", now)))
    charging = bool(_battery_state.get("charging", battery.get("charging", False)))
    moving = motion_state in ("运动中", "震动")
    rate = float(battery.get("moving_drain_pct_per_hour", 2.0) if moving
                 else battery.get("idle_drain_pct_per_hour", 0.5))
    if charging:
        pct = float(_battery_state.get("battery_pct", 100.0)) + elapsed / 3600.0 * float(battery.get("charge_pct_per_hour", 10.0))
    else:
        pct = float(_battery_state.get("battery_pct", 100.0)) - elapsed / 3600.0 * rate
    pct = max(0.0, min(100.0, pct))
    _battery_state = {"battery_pct": pct, "last_ts": now, "charging": charging}
    _atomic_write(BATTERY_STATE_PATH, _battery_state)
    min_voltage = float(battery.get("min_voltage", 3.3))
    max_voltage = float(battery.get("max_voltage", 4.2))
    voltage = min_voltage + (max_voltage - min_voltage) * pct / 100.0
    runtime = (pct / rate) if rate > 0 and not charging else None
    result = {"battery_pct": round(pct, 2), "battery_voltage": round(voltage, 3),
              "charging": charging, "estimated_runtime_hours": round(runtime, 2) if runtime is not None else None}
    return result


def sensors_present():
    """返回 MCU 侧传感器检测结果。"""
    if _HAS_BRIDGE:
        try:
            return Bridge.call("get_status") or {}
        except Exception:
            return {}
    return {"imu_present": False, "env_present": False}
