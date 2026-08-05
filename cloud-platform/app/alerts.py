# -*- coding: utf-8 -*-
"""告警 + 电子围栏判定引擎。"""
import math
import json
from models import Alert, Geofence


def _haversine(lat1, lon1, lat2, lon2):
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlam / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def _find_active(db, device_id, key):
    return db.query(Alert).filter(
        Alert.device_id == device_id,
        Alert.active_key == key,
        Alert.active.is_(True),
    ).first()


def _activate(db, device_id, key, atype, severity, message, value, ts):
    """同一异常持续存在时更新活动告警，不重复制造告警风暴。"""
    alert = _find_active(db, device_id, key)
    if alert:
        alert.last_seen_ts = ts
        alert.value = str(value)
        alert.message = message
        alert.severity = severity
        alert.occurrences = (alert.occurrences or 1) + 1
        return False
    db.add(Alert(
        device_id=device_id,
        type=atype,
        severity=severity,
        message=message,
        value=str(value),
        ts=ts,
        ack=False,
        active_key=key,
        active=True,
        opened_ts=ts,
        last_seen_ts=ts,
        occurrences=1,
    ))
    return True


def _resolve(db, device_id, key, ts):
    """指标恢复正常后关闭活动告警，保留历史记录。"""
    alert = _find_active(db, device_id, key)
    if alert:
        alert.active = False
        alert.resolved_ts = ts
        alert.last_seen_ts = ts
        alert.active_key = None
        return True
    return False


def evaluate(device, tel: dict, db) -> int:
    """根据遥测激活、更新或恢复告警；返回本轮新建告警数。"""
    try:
        cfg = json.loads(device.config or "{}")
    except Exception:
        cfg = {}
    thresholds = cfg.get("thresholds", {})
    ts = tel.get("ts")
    env = tel.get("env") or {}
    motion = tel.get("motion") or {}
    created = 0

    temp = env.get("temp")
    if temp is not None:
        temp_min = thresholds.get("temp_min", -999)
        temp_max = thresholds.get("temp_max", 999)
        if temp < temp_min:
            created += int(_activate(db, device.id, "temp:low", "temp", "critical", f"温度过低 {temp}°C (<{temp_min})", temp, ts))
            _resolve(db, device.id, "temp:high", ts)
        elif temp > temp_max:
            created += int(_activate(db, device.id, "temp:high", "temp", "critical", f"温度过高 {temp}°C (>{temp_max})", temp, ts))
            _resolve(db, device.id, "temp:low", ts)
        else:
            _resolve(db, device.id, "temp:low", ts)
            _resolve(db, device.id, "temp:high", ts)

    humidity = env.get("humidity")
    if humidity is not None:
        humidity_max = thresholds.get("humidity_max", 999)
        if humidity > humidity_max:
            created += int(_activate(db, device.id, "humidity:high", "humidity", "warning", f"湿度过高 {humidity}%", humidity, ts))
        else:
            _resolve(db, device.id, "humidity:high", ts)

    state = motion.get("state")
    if state is not None:
        if state == "震动":
            created += int(_activate(db, device.id, "shock", "shock", "warning", f"检测到震动 (幅值 {motion.get('accel_mag')}g)", state, ts))
        else:
            _resolve(db, device.id, "shock", ts)
        if state == "倾斜":
            created += int(_activate(db, device.id, "tilt", "tilt", "warning", f"检测到倾斜 {motion.get('tilt_deg')}°", state, ts))
        else:
            _resolve(db, device.id, "tilt", ts)

    location = tel.get("location") or {}
    if location.get("lat") is not None and location.get("lon") is not None:
        fences = db.query(Geofence).filter(Geofence.device_id == device.id).all()
        for fence in fences:
            key = f"geofence:{fence.id}"
            distance = _haversine(location["lat"], location["lon"], fence.lat, fence.lon)
            if distance > fence.radius_m:
                created += int(_activate(db, device.id, key, "geofence", "warning", f"离开围栏「{fence.name}」约 {int(distance)}m", int(distance), ts))
            else:
                _resolve(db, device.id, key, ts)
    return created
