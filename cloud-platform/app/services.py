# -*- coding: utf-8 -*-
"""物流资产追踪业务服务。路由层只负责参数与响应编排。"""
import hashlib
import hmac
import html
import json
import math
import os
import secrets
import time
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import desc, text
from sqlalchemy.exc import IntegrityError

import models

CONFIG_KEYS = {"thresholds", "sampling_interval_seconds", "report_interval_seconds", "power_saving", "geofence"}
SHIPMENT_TRANSITIONS = {
    "draft": {"ready", "cancelled"},
    "ready": {"in_transit", "cancelled"},
    "in_transit": {"delivered", "cancelled"},
    "delivered": {"completed", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}


def now_ms():
    return int(time.time() * 1000)


def password_hash(password):
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 210_000)
    return f"pbkdf2_sha256$210000${salt.hex()}${digest.hex()}"


def verify_password(password, encoded):
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def seed_demo(db):
    """对新旧数据库幂等补种租户、用户、温区、设备和运输中运单。"""
    tenant = db.query(models.Tenant).filter(models.Tenant.code == "demo").first()
    if not tenant:
        tenant = models.Tenant(code="demo", name="演示租户")
        db.add(tenant)
        db.flush()
    user = db.query(models.User).filter(models.User.username == "admin").first()
    if not user:
        # 优先使用环境变量中的强初始密码；未设置时退化为弱默认值并打印显式警告。
        initial_pw = os.getenv("ADMIN_INITIAL_PASSWORD")
        if not initial_pw:
            initial_pw = "admin123"
            print("WARNING: 未设置 ADMIN_INITIAL_PASSWORD，已使用弱默认密码 admin123，请尽快通过 /api/auth/change-password 修改", flush=True)
        user = models.User(username="admin", password_hash=password_hash(initial_pw), api_token=secrets.token_urlsafe(32), role="admin", tenant_id=tenant.id)
        db.add(user)
        db.flush()
    profiles = [("冷藏2-8°C", 2, 8), ("冷冻-25~-18°C", -25, -18), ("常温10-30°C", 10, 30), ("医药2-8°C", 2, 8)]
    for name, low, high in profiles:
        if not db.query(models.TemperatureProfile).filter(models.TemperatureProfile.tenant_id == tenant.id, models.TemperatureProfile.name == name).first():
            db.add(models.TemperatureProfile(tenant_id=tenant.id, name=name, min_temp=low, max_temp=high, description=f"{name}标准温区"))
    db.flush()
    device = db.query(models.Device).filter(models.Device.id == "UNOQ-DEMO-001").first()
    if not device:
        device = models.Device(id="UNOQ-DEMO-001", name="演示资产-001", type="parcel", token=os.getenv("DEMO_DEVICE_TOKEN", "demo-token-123"), tenant_id=tenant.id, config=json.dumps({"thresholds": {"temp_min": 2, "temp_max": 8, "humidity_max": 85}}, ensure_ascii=False))
        db.add(device)
    elif not device.tenant_id:
        device.tenant_id = tenant.id
    profile = db.query(models.TemperatureProfile).filter(models.TemperatureProfile.tenant_id == tenant.id, models.TemperatureProfile.name == "冷藏2-8°C").first()
    shipment = db.query(models.Shipment).filter(models.Shipment.shipment_no == "DEMO-SHIPMENT-001").first()
    if not shipment:
        snapshot = {"id": profile.id, "name": profile.name, "min_temp": profile.min_temp, "max_temp": profile.max_temp}
        shipment = models.Shipment(id="SHIP-DEMO-001", tenant_id=tenant.id, shipment_no="DEMO-SHIPMENT-001", name="演示冷链运单", status="in_transit", origin="演示仓库", destination="演示收货点", temperature_profile_id=profile.id, temperature_profile_snapshot=json.dumps(snapshot, ensure_ascii=False), started_ts=now_ms(), created_by=user.id)
        db.add(shipment)
        db.flush()
    binding = db.query(models.ShipmentDeviceBinding).filter(models.ShipmentDeviceBinding.shipment_id == shipment.id, models.ShipmentDeviceBinding.device_id == device.id, models.ShipmentDeviceBinding.active.is_(True)).first()
    if not binding:
        db.add(models.ShipmentDeviceBinding(shipment_id=shipment.id, device_id=device.id, active=True, bound_ts=now_ms()))
    # 演示资产：把演示设备登记为「车载」资产，便于资产一张图初始即有画面。
    asset = db.query(models.Asset).filter(models.Asset.id == "ASSET-DEMO-001").first()
    if not asset:
        db.add(models.Asset(
            id="ASSET-DEMO-001", tenant_id=tenant.id, name="演示冷链车-A01",
            asset_type="vehicle", owner="演示物流部",
            location=json.dumps({"lat": 31.2304, "lng": 121.4737, "addr": "上海市人民广场", "floor": ""}, ensure_ascii=False),
            meta=json.dumps({"note": "原型演示资产，由种子脚本创建"}, ensure_ascii=False),
            device_id=device.id,
        ))
    db.commit()


def public_user(user):
    return {"id": user.id, "username": user.username, "role": user.role, "tenant_id": user.tenant_id}


def active_shipment(db, device_id):
    binding = db.query(models.ShipmentDeviceBinding).join(models.Shipment).filter(models.ShipmentDeviceBinding.device_id == device_id, models.ShipmentDeviceBinding.active.is_(True), models.Shipment.status.in_(["draft", "ready", "in_transit"])).order_by(desc(models.ShipmentDeviceBinding.bound_ts)).first()
    return db.query(models.Shipment).filter(models.Shipment.id == binding.shipment_id).first() if binding else None


# ---- 资产管理（G1：资产实体模型 + 资产一张图）----
# 与 main 中的 DEVICE_OFFLINE_SECONDS 保持一致，用于计算在线/离线。
DEVICE_OFFLINE_SECONDS = int(os.getenv("DEVICE_OFFLINE_SECONDS", "120"))


def asset_status(db, asset):
    """动态计算资产状态：告警 > 在线 > 离线。"""
    if asset.device_id:
        alarm = db.query(models.Alert).filter(models.Alert.device_id == asset.device_id, models.Alert.active.is_(True)).first()
        if alarm:
            return "alarm"
    cutoff = now_ms() - DEVICE_OFFLINE_SECONDS * 1000
    if asset.last_seen and asset.last_seen >= cutoff:
        return "online"
    return "offline"


def asset_out(db, asset):
    """资产 ORM → 响应字典（status 动态计算）。"""
    try:
        location = json.loads(asset.location or "{}")
    except ValueError:
        location = {}
    try:
        meta = json.loads(asset.meta or "{}")
    except ValueError:
        meta = {}
    return {
        "id": asset.id,
        "tenant_id": asset.tenant_id,
        "name": asset.name,
        "asset_type": asset.asset_type,
        "owner": asset.owner,
        "status": asset_status(db, asset),
        "last_seen": asset.last_seen,
        "location": location,
        "meta": meta,
        "device_id": asset.device_id,
        "created_at": asset.created_at,
    }


def update_bound_assets(db, device, payload):
    """设备上报时，反查绑定到它的资产并刷新 last_seen 与 location。"""
    assets = db.query(models.Asset).filter(
        models.Asset.tenant_id == device.tenant_id,
        models.Asset.device_id == device.id,
    ).all()
    if not assets:
        return
    loc = payload.get("location") or {}
    lat, lng = loc.get("lat"), loc.get("lon")
    new_loc = None
    if lat is not None and lng is not None:
        new_loc = {"lat": lat, "lng": lng}
        if loc.get("address"):
            new_loc["addr"] = loc["address"]
        # 记录最近一次定位来源（wifi/高德=网络定位；dead-reckoning=惯导推算），
        # 供资产台账展示「定位来源」标记，无需额外字段/迁移（存于 location JSON）。
        if loc.get("source"):
            new_loc["source"] = loc["source"]
    ts = payload.get("ts") or now_ms()
    for a in assets:
        a.last_seen = ts
        if new_loc:
            try:
                old = json.loads(a.location or "{}")
            except ValueError:
                old = {}
            old.update(new_loc)
            a.location = json.dumps(old, ensure_ascii=False)


def shipment_dict(db, shipment, include_detail=False):
    data = {column.name: getattr(shipment, column.name) for column in shipment.__table__.columns}
    try:
        data["temperature_profile_snapshot"] = json.loads(shipment.temperature_profile_snapshot or "{}")
    except ValueError:
        data["temperature_profile_snapshot"] = {}
    bindings = db.query(models.ShipmentDeviceBinding).filter(models.ShipmentDeviceBinding.shipment_id == shipment.id, models.ShipmentDeviceBinding.active.is_(True)).all()
    data["device_ids"] = [row.device_id for row in bindings]
    if include_detail:
        events = db.query(models.ShipmentEvent).filter(models.ShipmentEvent.shipment_id == shipment.id).order_by(models.ShipmentEvent.ts).all()
        data["events"] = [{column.name: getattr(row, column.name) for column in row.__table__.columns} for row in events]
    return data


def create_shipment(db, data, user):
    profile = None
    if data.temperature_profile_id:
        profile = db.query(models.TemperatureProfile).filter(models.TemperatureProfile.id == data.temperature_profile_id, models.TemperatureProfile.tenant_id == user.tenant_id).first()
        if not profile:
            raise HTTPException(404, "温区不存在")
    shipment_id = "SHIP-" + secrets.token_hex(6).upper()
    shipment_no = data.shipment_no or f"WB-{datetime.now().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"
    snapshot = {} if not profile else {"id": profile.id, "name": profile.name, "min_temp": profile.min_temp, "max_temp": profile.max_temp}
    row = models.Shipment(id=shipment_id, tenant_id=user.tenant_id, shipment_no=shipment_no, name=data.name, origin=data.origin, destination=data.destination, temperature_profile_id=data.temperature_profile_id, temperature_profile_snapshot=json.dumps(snapshot, ensure_ascii=False), planned_start_ts=data.planned_start_ts, planned_end_ts=data.planned_end_ts, created_by=user.id)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "运单号已存在")
    add_shipment_event(db, row.id, "created", "创建运单", "运单已创建", user.id)
    db.commit()
    return row


def add_shipment_event(db, shipment_id, event_type, title, detail, user_id=None, ts=None):
    db.add(models.ShipmentEvent(shipment_id=shipment_id, event_type=event_type, title=title, detail=detail, ts=ts or now_ms(), operator_user_id=user_id))


def transition_shipment(db, shipment, status, user):
    if status not in SHIPMENT_TRANSITIONS.get(shipment.status, set()):
        raise HTTPException(409, f"运单不能从 {shipment.status} 流转到 {status}")
    timestamp = now_ms()
    shipment.status = status
    shipment.updated_at = datetime.now(timezone.utc).isoformat()
    if status == "in_transit": shipment.started_ts = timestamp
    if status == "delivered": shipment.delivered_ts = timestamp
    if status == "completed": shipment.completed_ts = timestamp
    if status == "cancelled": shipment.cancelled_ts = timestamp
    if status in {"completed", "cancelled"}:
        db.query(models.ShipmentDeviceBinding).filter(models.ShipmentDeviceBinding.shipment_id == shipment.id, models.ShipmentDeviceBinding.active.is_(True)).update({"active": False, "unbound_ts": timestamp})
    add_shipment_event(db, shipment.id, "status", "运单状态变更", f"状态变更为 {status}", user.id, timestamp)
    db.commit()


def bind_device(db, shipment, device_id, user):
    if shipment.status not in {"draft", "ready", "in_transit"}:
        raise HTTPException(409, "仅草稿、待运输或运输中运单可绑定设备")
    device = db.query(models.Device).filter(models.Device.id == device_id, models.Device.tenant_id == user.tenant_id).first()
    if not device:
        raise HTTPException(404, "设备不存在")
    if db.bind.dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    same = db.query(models.ShipmentDeviceBinding).filter(models.ShipmentDeviceBinding.shipment_id == shipment.id, models.ShipmentDeviceBinding.device_id == device_id, models.ShipmentDeviceBinding.active.is_(True)).first()
    if same:
        return
    other = db.query(models.ShipmentDeviceBinding).join(models.Shipment).filter(models.ShipmentDeviceBinding.device_id == device_id, models.ShipmentDeviceBinding.active.is_(True), models.Shipment.id != shipment.id).first()
    if other:
        db.rollback()
        raise HTTPException(409, "设备已绑定其他活动运单")
    db.add(models.ShipmentDeviceBinding(shipment_id=shipment.id, device_id=device_id, active=True, bound_ts=now_ms()))
    add_shipment_event(db, shipment.id, "device_bound", "绑定设备", f"已绑定设备 {device_id}", user.id)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        same = db.query(models.ShipmentDeviceBinding).filter(models.ShipmentDeviceBinding.shipment_id == shipment.id, models.ShipmentDeviceBinding.device_id == device_id, models.ShipmentDeviceBinding.active.is_(True)).first()
        if not same:
            raise HTTPException(409, "设备已绑定其他活动运单")


def haversine(lat1, lon1, lat2, lon2):
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dlam = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    value = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlam / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(value))


def distance_to_route(lat, lon, path):
    """将经纬度投影到局部米制平面，计算点到折线段的近似距离。"""
    if not path:
        return None
    ref_lat = math.radians(lat)
    def xy(point):
        return ((point["lon"] - lon) * 111320 * math.cos(ref_lat), (point["lat"] - lat) * 110540)
    points = [xy(point) for point in path]
    if len(points) == 1:
        return math.hypot(*points[0])
    nearest = float("inf")
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        dx, dy = x2 - x1, y2 - y1
        ratio = 0 if dx == dy == 0 else max(0, min(1, -(x1 * dx + y1 * dy) / (dx * dx + dy * dy)))
        nearest = min(nearest, math.hypot(x1 + ratio * dx, y1 + ratio * dy))
    return nearest


def _find_alert(db, device_id, key):
    return db.query(models.Alert).filter(models.Alert.device_id == device_id, models.Alert.active_key == key, models.Alert.active.is_(True)).first()


def activate_alert(db, device, shipment, key, alert_type, severity, message, value, ts):
    alert = _find_alert(db, device.id, key)
    if alert:
        alert.last_seen_ts, alert.value, alert.message = ts, str(value), message
        alert.occurrences = (alert.occurrences or 1) + 1
        return False
    alert = models.Alert(device_id=device.id, shipment_id=shipment.id if shipment else None, type=alert_type, severity=severity, message=message, value=str(value), ts=ts, ack=False, active_key=key, active=True, opened_ts=ts, last_seen_ts=ts, occurrences=1)
    db.add(alert)
    db.flush()
    tenant_id = shipment.tenant_id if shipment else device.tenant_id
    db.add(models.Notification(tenant_id=tenant_id, shipment_id=shipment.id if shipment else None, alert_id=alert.id, channel="in_app", status="created", title=f"{severity} 告警", content=message))
    for channel in ("wechat", "sms"):
        db.add(models.Notification(tenant_id=tenant_id, shipment_id=shipment.id if shipment else None, alert_id=alert.id, channel=channel, status="skipped", title=f"{severity} 告警", content=f"演示环境未发送：{message}"))
    return True


def resolve_alert(db, device_id, key, ts):
    alert = _find_alert(db, device_id, key)
    if alert:
        alert.active, alert.resolved_ts, alert.last_seen_ts, alert.active_key = False, ts, ts, None


def evaluate_telemetry(db, device, shipment, payload):
    ts = payload["ts"]
    env, motion, power, location = (payload.get(name) or {} for name in ("env", "motion", "power", "location"))
    try: config = json.loads(device.config or "{}")
    except ValueError: config = {}
    thresholds = config.get("thresholds", {})
    if shipment:
        try: snapshot = json.loads(shipment.temperature_profile_snapshot or "{}")
        except ValueError: snapshot = {}
        thresholds = {**thresholds, "temp_min": snapshot.get("min_temp", thresholds.get("temp_min")), "temp_max": snapshot.get("max_temp", thresholds.get("temp_max"))}
    created = 0
    temp = env.get("temp")
    if temp is not None:
        low, high = thresholds.get("temp_min"), thresholds.get("temp_max")
        if low is not None and temp < low:
            created += activate_alert(db, device, shipment, "temp:low", "temp", "critical", f"温度过低 {temp}°C（下限 {low}°C）", temp, ts)
            resolve_alert(db, device.id, "temp:high", ts)
        elif high is not None and temp > high:
            created += activate_alert(db, device, shipment, "temp:high", "temp", "critical", f"温度过高 {temp}°C（上限 {high}°C）", temp, ts)
            resolve_alert(db, device.id, "temp:low", ts)
        else:
            resolve_alert(db, device.id, "temp:low", ts); resolve_alert(db, device.id, "temp:high", ts)
    humidity = env.get("humidity")
    if humidity is not None:
        humidity_max = thresholds.get("humidity_max")
        if humidity_max is not None and humidity > humidity_max:
            created += activate_alert(db, device, shipment, "humidity:high", "humidity", "warning", f"湿度过高 {humidity}%（上限 {humidity_max}%）", humidity, ts)
        else:
            resolve_alert(db, device.id, "humidity:high", ts)
    state = motion.get("state")
    if state is not None:
        if state == "震动":
            created += activate_alert(db, device, shipment, "shock", "shock", "warning", f"检测到震动（幅值 {motion.get('accel_mag')}g）", motion.get("accel_mag") if motion.get("accel_mag") is not None else state, ts)
        else:
            resolve_alert(db, device.id, "shock", ts)
        if state == "倾斜":
            created += activate_alert(db, device, shipment, "tilt", "tilt", "warning", f"检测到倾斜 {motion.get('tilt_deg')}°", motion.get("tilt_deg") if motion.get("tilt_deg") is not None else state, ts)
        else:
            resolve_alert(db, device.id, "tilt", ts)
    battery = power.get("battery_pct")
    if battery is not None:
        if battery <= 10:
            created += activate_alert(db, device, shipment, "battery:critical", "battery", "critical", f"设备电量严重不足：{battery}%", battery, ts)
            resolve_alert(db, device.id, "battery:low", ts)
        elif battery <= 20:
            created += activate_alert(db, device, shipment, "battery:low", "battery", "warning", f"设备电量偏低：{battery}%", battery, ts)
            resolve_alert(db, device.id, "battery:critical", ts)
        else:
            resolve_alert(db, device.id, "battery:low", ts); resolve_alert(db, device.id, "battery:critical", ts)
    if shipment and location.get("lat") is not None and location.get("lon") is not None:
        created += evaluate_route(db, device, shipment, location, ts)
    created += evaluate_geofences(db, device, shipment, location, ts)
    return int(created)


def evaluate_route(db, device, shipment, location, ts):
    route = db.query(models.Route).filter(models.Route.shipment_id == shipment.id).first()
    if not route:
        return 0
    try: path = json.loads(route.path_json or "[]")
    except ValueError: path = []
    distance = distance_to_route(location["lat"], location["lon"], path)
    created = 0
    key = f"route:deviation:{shipment.id}"
    if distance is not None and distance > route.deviation_threshold_m:
        first = db.query(models.Telemetry).filter(models.Telemetry.shipment_id == shipment.id, models.Telemetry.ts >= ts - route.deviation_dwell_seconds * 1000, models.Telemetry.lat.isnot(None)).order_by(models.Telemetry.ts).first()
        if route.deviation_dwell_seconds == 0 or (first and distance_to_route(first.lat, first.lon, path) > route.deviation_threshold_m):
            created += activate_alert(db, device, shipment, key, "route_deviation", "warning", f"持续偏离规划路线，当前约 {int(distance)} 米", int(distance), ts)
    else: resolve_alert(db, device.id, key, ts)
    stationary_key = f"route:stationary:{shipment.id}"
    old = db.query(models.Telemetry).filter(models.Telemetry.shipment_id == shipment.id, models.Telemetry.ts <= ts - route.stationary_dwell_seconds * 1000, models.Telemetry.lat.isnot(None)).order_by(desc(models.Telemetry.ts)).first()
    if old and haversine(old.lat, old.lon, location["lat"], location["lon"]) <= route.stationary_threshold_m:
        created += activate_alert(db, device, shipment, stationary_key, "stationary", "warning", f"运输停留已达到 {route.stationary_dwell_seconds} 秒", route.stationary_dwell_seconds, ts)
    elif old: resolve_alert(db, device.id, stationary_key, ts)
    return int(created)


def evaluate_geofences(db, device, shipment, location, ts):
    if location.get("lat") is None or location.get("lon") is None:
        return 0
    created = 0
    fences = db.query(models.Geofence).filter(models.Geofence.device_id == device.id, models.Geofence.enabled.is_(True), models.Geofence.fence_type == "circle").all()
    for fence in fences:
        inside = haversine(location["lat"], location["lon"], fence.lat, fence.lon) <= fence.radius_m
        previous = db.query(models.GeofenceEvent).filter(models.GeofenceEvent.geofence_id == fence.id).order_by(desc(models.GeofenceEvent.ts)).first()
        previous_inside = previous.event_type == "enter" if previous else None
        event_type = "enter" if inside else "exit"
        if previous_inside is None or inside != previous_inside:
            if fence.trigger_mode in {"both", event_type}:
                distance = haversine(location["lat"], location["lon"], fence.lat, fence.lon)
                db.add(models.GeofenceEvent(geofence_id=fence.id, device_id=device.id, shipment_id=shipment.id if shipment else None, event_type=event_type, lat=location["lat"], lon=location["lon"], distance_m=distance, ts=ts))
                add_shipment_event(db, shipment.id, f"geofence_{event_type}", "围栏事件", f"设备{('进入' if inside else '离开')}围栏「{fence.name}」", ts=ts) if shipment else None
                if not inside:
                    created += activate_alert(db, device, shipment, f"geofence:{fence.id}", "geofence", "warning", f"设备离开围栏「{fence.name}」", int(distance), ts)
                else: resolve_alert(db, device.id, f"geofence:{fence.id}", ts)
    return int(created)


def process_telemetry(db, device, payload):
    event_id = payload.get("event_id")
    if event_id:
        existing = db.query(models.Telemetry).filter(models.Telemetry.device_id == device.id, models.Telemetry.event_id == event_id).first()
        if existing:
            return {"ok": True, "telemetry_id": existing.id, "alerts": 0, "duplicate": True}
    shipment = active_shipment(db, device.id)
    loc, env, imu, motion, power = (payload.get(name) or {} for name in ("location", "env", "imu", "motion", "power"))
    telemetry = models.Telemetry(event_id=event_id, device_id=device.id, shipment_id=shipment.id if shipment else None, ts=payload["ts"], lat=loc.get("lat"), lon=loc.get("lon"), accuracy=loc.get("accuracy"), source=loc.get("source"), temp=env.get("temp"), humidity=env.get("humidity"), pressure=env.get("pressure"), ax=imu.get("ax"), ay=imu.get("ay"), az=imu.get("az"), motion_state=motion.get("state"), motion_conf=motion.get("confidence"), battery_pct=power.get("battery_pct"), battery_voltage=power.get("battery_voltage"), charging=power.get("charging"), estimated_runtime_hours=power.get("estimated_runtime_hours"))
    device.last_seen_at = now_ms()
    if power.get("battery_pct") is not None: device.last_battery_pct = power["battery_pct"]
    if power.get("estimated_runtime_hours") is not None: device.estimated_runtime_hours = power["estimated_runtime_hours"]
    # 资产联动：有设备绑定的资产，位置与最后上报随设备上报刷新。
    update_bound_assets(db, device, payload)
    db.add(telemetry)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if event_id:
            existing = db.query(models.Telemetry).filter(models.Telemetry.device_id == device.id, models.Telemetry.event_id == event_id).first()
            if existing:
                return {"ok": True, "telemetry_id": existing.id, "alerts": 0, "duplicate": True}
        raise
    alerts = evaluate_telemetry(db, device, shipment, payload)
    db.commit()
    return {"ok": True, "telemetry_id": telemetry.id, "alerts": alerts, "duplicate": False, "shipment_id": shipment.id if shipment else None}


def compliance_summary(db, shipment):
    try: snapshot = json.loads(shipment.temperature_profile_snapshot or "{}")
    except ValueError: snapshot = {}
    start = shipment.started_ts or shipment.planned_start_ts or 0
    end = shipment.completed_ts or shipment.delivered_ts or shipment.planned_end_ts or now_ms()
    rows = db.query(models.Telemetry).filter(models.Telemetry.shipment_id == shipment.id, models.Telemetry.ts >= start, models.Telemetry.ts <= end, models.Telemetry.temp.isnot(None)).order_by(models.Telemetry.ts).all()
    values = [row.temp for row in rows]
    low, high = snapshot.get("min_temp"), snapshot.get("max_temp")
    excursions, total_ms, longest_ms, current_start, previous_ts = 0, 0, 0, None, None
    intervals = []
    for row in rows:
        out = (low is not None and row.temp < low) or (high is not None and row.temp > high)
        if out and current_start is None: excursions, current_start = excursions + 1, row.ts
        if not out and current_start is not None:
            duration = max(0, row.ts - current_start); total_ms += duration; longest_ms = max(longest_ms, duration); current_start = None
        if previous_ts is not None: intervals.append(row.ts - previous_ts)
        previous_ts = row.ts
    if current_start is not None:
        duration = max(0, min(end, rows[-1].ts) - current_start); total_ms += duration; longest_ms = max(longest_ms, duration)
    expected_interval = sorted(intervals)[len(intervals) // 2] if intervals else 60_000
    expected_samples = max(1, int((end - start) / max(expected_interval, 1)) + 1) if start and end > start else len(rows)
    coverage = min(100.0, len(rows) / expected_samples * 100) if expected_samples else 0
    return {"shipment_id": shipment.id, "temperature_profile": snapshot, "period": {"start_ts": start, "end_ts": end}, "sample_count": len(rows), "min": round(min(values), 2) if values else None, "max": round(max(values), 2) if values else None, "avg": round(sum(values) / len(values), 2) if values else None, "sampling_coverage_pct": round(coverage, 2), "excursion_count": excursions, "total_excursion_minutes": round(total_ms / 60000, 2), "longest_excursion_minutes": round(longest_ms / 60000, 2), "state": "no_data" if not values else ("non_compliant" if excursions else "compliant")}


def compliance_html(shipment, summary):
    state = {"no_data": "无数据", "non_compliant": "不合规", "compliant": "合规"}[summary["state"]]
    profile = summary["temperature_profile"]
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>冷链合规报告</title><style>body{{font-family:sans-serif;max-width:900px;margin:40px auto;color:#222}}table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #bbb;padding:10px;text-align:left}}h1{{text-align:center}}@media print{{button{{display:none}}}}</style></head><body><button onclick="print()">打印</button><h1>冷链合规报告</h1><p>运单号：{html.escape(shipment.shipment_no)}</p><p>温区：{html.escape(str(profile.get('name', '未设置')))}（{profile.get('min_temp', '-')} 至 {profile.get('max_temp', '-')}°C）</p><table><tr><th>判定</th><td>{state}</td><th>采样数</th><td>{summary['sample_count']}</td></tr><tr><th>最低/最高/平均温度</th><td colspan="3">{summary['min']} / {summary['max']} / {summary['avg']}°C</td></tr><tr><th>采样覆盖率</th><td>{summary['sampling_coverage_pct']}%</td><th>超温次数</th><td>{summary['excursion_count']}</td></tr><tr><th>累计超温</th><td>{summary['total_excursion_minutes']} 分钟</td><th>最长超温</th><td>{summary['longest_excursion_minutes']} 分钟</td></tr></table><p>生成时间：{datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')}</p></body></html>"""
