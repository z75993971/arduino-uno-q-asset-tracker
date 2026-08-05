# -*- coding: utf-8 -*-
"""物流资产追踪 FastAPI 路由编排。业务逻辑集中在 services.py。"""
import asyncio
import json
import os
import secrets
import sys
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from collections import defaultdict, deque
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import desc, func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import models
import services
from db import SessionLocal, init_db
from ingest import process
from schemas import (AlertOut, AssetIn, AssetOut, AssetUpdateIn, BindDeviceAssetIn, BindDeviceIn, ChangePasswordIn, DeviceConfigAckIn, DeviceConfigJobIn, DeviceOut,
                     GeofenceIn, GeofenceOut, HandoverIn, LatestOut, LoginIn, MaintenanceIn, MaintenanceOut, MaintenanceUpdateIn, RouteIn,
                     ShipmentIn, ShipmentTransitionIn, TelemetryIn, TemperatureProfileIn,
                     TenantIn, UserIn, PositioningIn, PositioningSampleOut, PositioningStatsOut)

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "change-me-admin")
DEVICE_OFFLINE_SECONDS = int(os.getenv("DEVICE_OFFLINE_SECONDS", "120"))
SUBS: dict[str, set] = {}
LATEST: dict[str, dict] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        services.seed_demo(db)
    finally:
        db.close()
    from mqtt_consumer import start as mqtt_start
    mqtt_start()
    yield


# 默认关闭交互式文档与 OpenAPI Schema，避免在生产环境泄露完整 API 面。
# 仅在显式设置 ENABLE_DOCS=1 时开启（如本地调试）。
_ENABLE_DOCS = os.getenv("ENABLE_DOCS", "0") == "1"
app = FastAPI(
    title="物流资产追踪云平台", version="1.0.0", lifespan=lifespan,
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url="/redoc" if _ENABLE_DOCS else None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)
_default_origins = "http://localhost,http://localhost:3000,http://localhost:5173,http://127.0.0.1,http://127.0.0.1:3000,http://127.0.0.1:5173"
# 原型联调开关：显式设置 CORS_ALLOW_ALL=1 时允许任意来源（用于板端浏览器跨域拉取资产）。
# 生产环境请勿设置，继续使用 CORS_ORIGINS 白名单（禁用通配符 *）。
if os.getenv("CORS_ALLOW_ALL") == "1":
    _cors_origins = ["*"]
    _cors_credentials = False
else:
    _cors_origins = [origin.strip() for origin in os.getenv("CORS_ORIGINS", _default_origins).split(",") if origin.strip()]
    if "*" in _cors_origins:
        raise RuntimeError("CORS_ORIGINS 禁止使用通配符 *")
    _cors_credentials = True
app.add_middleware(CORSMiddleware, allow_origins=_cors_origins, allow_credentials=_cors_credentials, allow_methods=["*"], allow_headers=["*"])


# 登录防暴破：按客户端 IP 限速（单容器内存计数，足够当前规模）。
_LOGIN_LIMIT = 10
_LOGIN_WINDOW = 60
_login_hits: dict[str, deque] = defaultdict(deque)


@app.middleware("http")
async def login_rate_limit(request: Request, call_next):
    if request.url.path == "/api/auth/login" and request.method == "POST":
        ip = request.client.host if request.client else "unknown"
        now = time.time()
        dq = _login_hits[ip]
        while dq and dq[0] < now - _LOGIN_WINDOW:
            dq.popleft()
        if len(dq) >= _LOGIN_LIMIT:
            return JSONResponse(status_code=429, content={"detail": "登录尝试过于频繁，请 60 秒后再试"})
        dq.append(now)
    return await call_next(request)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def bearer(authorization):
    return authorization[7:] if authorization.startswith("Bearer ") else authorization


def enabled_tenant(db, tenant_id):
    return db.query(models.Tenant).filter(models.Tenant.id == tenant_id, models.Tenant.enabled.is_(True)).first()


def auth_user(authorization: str = Header(default=""), db: Session = Depends(get_db)):
    token = bearer(authorization)
    if token == ADMIN_TOKEN:
        tenant = db.query(models.Tenant).filter(models.Tenant.code == "demo", models.Tenant.enabled.is_(True)).first()
        if not tenant:
            raise HTTPException(401, "用户令牌无效或租户已停用")
        return SimpleNamespace(id=None, username="legacy-admin", role="admin", tenant_id=tenant.id)
    user = db.query(models.User).join(models.Tenant).filter(models.User.api_token == token, models.User.enabled.is_(True), models.Tenant.enabled.is_(True)).first()
    if not user:
        raise HTTPException(401, "用户令牌无效或缺失")
    return user


def require_write(user=Depends(auth_user)):
    if user.role not in {"admin", "operator"}:
        raise HTTPException(403, "需要管理员或操作员权限")
    return user


def require_admin(user=Depends(auth_user)):
    if user.role != "admin":
        raise HTTPException(403, "仅管理员可执行此操作")
    return user


def auth_device(authorization: str = Header(default=""), token: str = Query(default=""), db: Session = Depends(get_db)):
    value = bearer(authorization) or token
    device = db.query(models.Device).join(models.Tenant).filter(models.Device.token == value, models.Device.status == "active", models.Tenant.enabled.is_(True)).first()
    if not device:
        raise HTTPException(401, "设备令牌无效或缺失")
    return device


def auth_device_or_user(device_id: str, authorization: str = Header(default=""), db: Session = Depends(get_db)):
    token = bearer(authorization)
    device = db.query(models.Device).join(models.Tenant).filter(models.Device.id == device_id, models.Device.status == "active", models.Tenant.enabled.is_(True)).first()
    if not device:
        raise HTTPException(404, "设备不存在")
    if token == device.token:
        return device
    if token == ADMIN_TOKEN:
        tenant = db.query(models.Tenant).filter(models.Tenant.code == "demo", models.Tenant.enabled.is_(True)).first()
        if tenant and tenant.id == device.tenant_id:
            return device
        raise HTTPException(404, "设备不存在")
    user = db.query(models.User).join(models.Tenant).filter(models.User.api_token == token, models.User.enabled.is_(True), models.Tenant.enabled.is_(True)).first()
    if not user or user.tenant_id != device.tenant_id:
        raise HTTPException(404, "设备不存在")
    return device


def auth_target_device(device_id: str, authorization: str = Header(default=""), db: Session = Depends(get_db)):
    """配置 ACK 仅接受路径中目标设备自己的 Bearer token。"""
    token = bearer(authorization)
    device = db.query(models.Device).join(models.Tenant).filter(
        models.Device.id == device_id,
        models.Device.token == token,
        models.Device.status == "active",
        models.Tenant.enabled.is_(True),
    ).first()
    if not device:
        raise HTTPException(401, "仅目标设备可确认配置")
    return device


def tenant_device(db, device_id, user):
    device = db.query(models.Device).filter(models.Device.id == device_id, models.Device.tenant_id == user.tenant_id).first()
    if not device:
        raise HTTPException(404, "设备不存在")
    return device


def tenant_shipment(db, shipment_id, user):
    shipment = db.query(models.Shipment).filter(models.Shipment.id == shipment_id, models.Shipment.tenant_id == user.tenant_id).first()
    if not shipment:
        raise HTTPException(404, "运单不存在")
    return shipment


def commit_or_conflict(db, message):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, message)


def ensure_tenant(row, user):
    if user.tenant_id is not None and getattr(row, "tenant_id", user.tenant_id) != user.tenant_id:
        raise HTTPException(404, "资源不存在")
    return row


def device_out(device, include_token=False):
    cutoff = services.now_ms() - DEVICE_OFFLINE_SECONDS * 1000
    return DeviceOut(id=device.id, name=device.name, type=device.type, token=device.token if include_token else None,
                     created_at=device.created_at, last_seen_at=device.last_seen_at, online=bool(device.last_seen_at and device.last_seen_at >= cutoff),
                     status=device.status, tenant_id=device.tenant_id, config_version=device.config_version,
                     applied_config_version=device.applied_config_version, last_battery_pct=device.last_battery_pct,
                     estimated_runtime_hours=device.estimated_runtime_hours)


def latest_dict(device_id, payload, shipment_id=None):
    return {"device_id": device_id, "ts": payload.get("ts"), "location": payload.get("location"), "env": payload.get("env"),
            "imu": payload.get("imu"), "motion": payload.get("motion"), "power": payload.get("power"), "shipment_id": shipment_id}


async def broadcast(device_id, latest):
    LATEST[device_id] = latest
    for queue in list(SUBS.get(device_id, [])):
        await queue.put(latest)


def time_range(hours, from_ts=None, to_ts=None):
    end = to_ts if to_ts is not None else services.now_ms()
    start = from_ts if from_ts is not None else end - hours * 3_600_000
    if start > end:
        raise HTTPException(422, "from_ts 不能大于 to_ts")
    return start, end


@app.post("/api/auth/login")
def login(data: LoginIn, db: Session = Depends(get_db)):
    user = db.query(models.User).join(models.Tenant).filter(models.User.username == data.username, models.User.enabled.is_(True), models.Tenant.enabled.is_(True)).first()
    if not user or not services.verify_password(data.password, user.password_hash):
        raise HTTPException(401, "用户名或密码错误")
    return {"api_token": user.api_token, "token_type": "Bearer", "user": services.public_user(user)}


@app.post("/api/auth/change-password")
def change_password(data: ChangePasswordIn, user=Depends(auth_user), db: Session = Depends(get_db)):
    """已登录用户修改自己的密码（强制旧密码校验）。"""
    if not services.verify_password(data.old_password, user.password_hash):
        raise HTTPException(400, "原密码错误")
    if len(data.new_password) < 8:
        raise HTTPException(422, "新密码至少 8 位")
    user.password_hash = services.password_hash(data.new_password)
    db.commit()
    return {"ok": True}


@app.get("/api/auth/me")
def me(user=Depends(auth_user)):
    return services.public_user(user)


@app.get("/api/tenants")
def list_tenants(_: object = Depends(require_admin), db: Session = Depends(get_db)):
    return [{column.name: getattr(row, column.name) for column in row.__table__.columns} for row in db.query(models.Tenant).all()]


@app.post("/api/tenants")
def create_tenant(data: TenantIn, _: object = Depends(require_admin), db: Session = Depends(get_db)):
    row = models.Tenant(code=data.code, name=data.name); db.add(row); commit_or_conflict(db, "租户代码已存在"); db.refresh(row)
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


@app.get("/api/users")
def list_users(user=Depends(require_admin), db: Session = Depends(get_db)):
    return [services.public_user(row) for row in db.query(models.User).filter(models.User.tenant_id == user.tenant_id).all()]


@app.post("/api/users")
def create_user(data: UserIn, user=Depends(require_admin), db: Session = Depends(get_db)):
    if data.role not in {"admin", "operator", "viewer"}: raise HTTPException(422, "角色必须是 admin、operator 或 viewer")
    if data.tenant_id is not None and data.tenant_id != user.tenant_id:
        raise HTTPException(403, "普通租户管理员不能为其他租户创建用户")
    row = models.User(username=data.username, password_hash=services.password_hash(data.password), api_token=secrets.token_urlsafe(32), role=data.role, tenant_id=user.tenant_id)
    db.add(row); commit_or_conflict(db, "用户名已存在"); db.refresh(row)
    return {**services.public_user(row), "api_token": row.api_token}


@app.post("/api/ingest")
async def ingest(payload: TelemetryIn, device: models.Device = Depends(auth_device), db: Session = Depends(get_db)):
    if payload.device_id != device.id: raise HTTPException(403, "上报设备与令牌不匹配")
    data = payload.model_dump()
    result = process(data, device, db)
    if not result.get("duplicate"):
        await broadcast(device.id, latest_dict(device.id, data, result.get("shipment_id")))
    return result


@app.post("/api/devices/register", response_model=DeviceOut)
def register(name: str = "未命名", type: str = "parcel", thresholds: Optional[dict] = None, user=Depends(require_admin), db: Session = Depends(get_db)):
    row = models.Device(id="UNOQ-" + secrets.token_hex(4).upper(), name=name, type=type, token=secrets.token_hex(16), tenant_id=user.tenant_id, config=json.dumps({"thresholds": thresholds or {}}, ensure_ascii=False))
    db.add(row); db.commit(); return device_out(row, True)


@app.get("/api/devices", response_model=list[DeviceOut])
def list_devices(user=Depends(auth_user), db: Session = Depends(get_db)):
    return [device_out(row) for row in db.query(models.Device).filter(models.Device.tenant_id == user.tenant_id).all()]


@app.get("/api/devices/{device_id}/latest", response_model=LatestOut)
def latest(device_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    device = ensure_tenant(db.query(models.Device).filter(models.Device.id == device_id).first() or (_ for _ in ()).throw(HTTPException(404, "设备不存在")), user)
    if device_id in LATEST: return LatestOut(**LATEST[device_id])
    row = db.query(models.Telemetry).filter(models.Telemetry.device_id == device_id).order_by(desc(models.Telemetry.ts)).first()
    if not row: raise HTTPException(404, "无数据")
    return LatestOut(device_id=device.id, ts=row.ts, shipment_id=row.shipment_id,
                     location={"lat": row.lat, "lon": row.lon, "accuracy": row.accuracy, "source": row.source},
                     env={"temp": row.temp, "humidity": row.humidity, "pressure": row.pressure},
                     imu={"ax": row.ax, "ay": row.ay, "az": row.az}, motion={"state": row.motion_state, "confidence": row.motion_conf},
                     power={"battery_pct": row.battery_pct, "battery_voltage": row.battery_voltage, "charging": row.charging, "estimated_runtime_hours": row.estimated_runtime_hours})


@app.get("/api/devices/{device_id}/history")
def history(device_id: str, hours: int = Query(24, ge=1, le=2160), from_ts: Optional[int] = None, to_ts: Optional[int] = None, limit: int = Query(2000, ge=1, le=10000), user=Depends(auth_user), db: Session = Depends(get_db)):
    tenant_device(db, device_id, user)
    start, end = time_range(hours, from_ts, to_ts)
    rows = db.query(models.Telemetry).filter(models.Telemetry.device_id == device_id, models.Telemetry.ts >= start, models.Telemetry.ts <= end).order_by(desc(models.Telemetry.ts)).limit(limit).all()
    return [{"id": r.id, "event_id": r.event_id, "shipment_id": r.shipment_id, "ts": r.ts, "lat": r.lat, "lon": r.lon, "temp": r.temp, "humidity": r.humidity, "pressure": r.pressure, "motion_state": r.motion_state, "source": r.source, "battery_pct": r.battery_pct, "battery_voltage": r.battery_voltage, "charging": r.charging, "estimated_runtime_hours": r.estimated_runtime_hours} for r in rows]


@app.get("/api/devices/{device_id}/track")
def track(device_id: str, hours: int = Query(24, ge=1, le=2160), from_ts: Optional[int] = None, to_ts: Optional[int] = None, limit: int = Query(5000, ge=1, le=20000), user=Depends(auth_user), db: Session = Depends(get_db)):
    tenant_device(db, device_id, user)
    start, end = time_range(hours, from_ts, to_ts)
    rows = db.query(models.Telemetry).filter(models.Telemetry.device_id == device_id, models.Telemetry.ts >= start, models.Telemetry.ts <= end, models.Telemetry.lat.isnot(None), models.Telemetry.lon.isnot(None)).order_by(models.Telemetry.ts).limit(limit).all()
    return {"device_id": device_id, "from_ts": start, "to_ts": end, "points": [{"ts": r.ts, "lat": r.lat, "lon": r.lon} for r in rows]}


@app.get("/api/devices/{device_id}/environment/trend")
def environment_trend(device_id: str, hours: int = Query(24, ge=1, le=2160), bucket_minutes: int = Query(60, ge=1, le=1440), user=Depends(auth_user), db: Session = Depends(get_db)):
    tenant_device(db, device_id, user)
    start, end = time_range(hours); bucket_ms = bucket_minutes * 60000; buckets = {}
    rows = db.query(models.Telemetry).filter(models.Telemetry.device_id == device_id, models.Telemetry.ts >= start, models.Telemetry.ts <= end).order_by(models.Telemetry.ts).all()
    for row in rows:
        item = buckets.setdefault((row.ts // bucket_ms) * bucket_ms, {"temp": [], "humidity": [], "pressure": []})
        for key in item:
            value = getattr(row, key)
            if value is not None: item[key].append(value)
    metric = lambda values: {"avg": round(sum(values) / len(values), 2), "min": min(values), "max": max(values)} if values else {"avg": None, "min": None, "max": None}
    return {"device_id": device_id, "from_ts": start, "to_ts": end, "bucket_ms": bucket_ms, "points": [{"ts": ts, "count": max((len(v) for v in values.values()), default=0), **{key: metric(value) for key, value in values.items()}} for ts, values in sorted(buckets.items())]}


@app.get("/api/temperature-profiles")
def temperature_profiles(user=Depends(auth_user), db: Session = Depends(get_db)):
    return [{column.name: getattr(row, column.name) for column in row.__table__.columns} for row in db.query(models.TemperatureProfile).filter(models.TemperatureProfile.tenant_id == user.tenant_id).all()]


@app.post("/api/temperature-profiles")
def create_temperature_profile(data: TemperatureProfileIn, user=Depends(require_write), db: Session = Depends(get_db)):
    if data.min_temp >= data.max_temp: raise HTTPException(422, "温区下限必须小于上限")
    row = models.TemperatureProfile(tenant_id=user.tenant_id, **data.model_dump()); db.add(row); commit_or_conflict(db, "同租户温区名称已存在"); db.refresh(row)
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


@app.get("/api/shipments")
def list_shipments(status: Optional[str] = None, user=Depends(auth_user), db: Session = Depends(get_db)):
    query = db.query(models.Shipment).filter(models.Shipment.tenant_id == user.tenant_id)
    if status: query = query.filter(models.Shipment.status == status)
    return [services.shipment_dict(db, row) for row in query.order_by(desc(models.Shipment.created_at)).all()]


@app.post("/api/shipments")
def create_shipment(data: ShipmentIn, user=Depends(require_write), db: Session = Depends(get_db)):
    return services.shipment_dict(db, services.create_shipment(db, data, user), True)


@app.get("/api/shipments/{shipment_id}")
def get_shipment(shipment_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    row = db.query(models.Shipment).filter(models.Shipment.id == shipment_id).first()
    if not row: raise HTTPException(404, "运单不存在")
    ensure_tenant(row, user); return services.shipment_dict(db, row, True)


@app.post("/api/shipments/{shipment_id}/transition")
def transition(shipment_id: str, data: ShipmentTransitionIn, user=Depends(require_write), db: Session = Depends(get_db)):
    row = db.query(models.Shipment).filter(models.Shipment.id == shipment_id).first()
    if not row: raise HTTPException(404, "运单不存在")
    ensure_tenant(row, user); services.transition_shipment(db, row, data.status, user); return services.shipment_dict(db, row, True)


@app.post("/api/shipments/{shipment_id}/bind-device")
def bind_device(shipment_id: str, data: BindDeviceIn, user=Depends(require_write), db: Session = Depends(get_db)):
    row = db.query(models.Shipment).filter(models.Shipment.id == shipment_id).first()
    if not row: raise HTTPException(404, "运单不存在")
    ensure_tenant(row, user); services.bind_device(db, row, data.device_id, user); return services.shipment_dict(db, row, True)


@app.get("/api/devices/{device_id}/shipment")
def device_shipment(device_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    device = db.query(models.Device).filter(models.Device.id == device_id).first()
    if not device: raise HTTPException(404, "设备不存在")
    ensure_tenant(device, user); row = services.active_shipment(db, device_id)
    return services.shipment_dict(db, row, True) if row else None


@app.get("/api/shipments/{shipment_id}/handovers")
def handovers(shipment_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    tenant_shipment(db, shipment_id, user)
    rows = db.query(models.Handover).filter(models.Handover.shipment_id == shipment_id).order_by(models.Handover.ts).all()
    return [{column.name: getattr(row, column.name) for column in row.__table__.columns} for row in rows]


@app.post("/api/shipments/{shipment_id}/handovers")
def create_handover(shipment_id: str, data: HandoverIn, user=Depends(require_write), db: Session = Depends(get_db)):
    shipment = db.query(models.Shipment).filter(models.Shipment.id == shipment_id).first()
    if not shipment: raise HTTPException(404, "运单不存在")
    ensure_tenant(shipment, user); values = data.model_dump(); values["ts"] = values["ts"] or services.now_ms()
    row = models.Handover(shipment_id=shipment_id, created_by=user.id, **values); db.add(row)
    services.add_shipment_event(db, shipment_id, "handover", "运输交接", f"{data.from_party} 交接给 {data.to_party}，签收人：{data.signed_by or '未填写'}", user.id, values["ts"])
    db.commit(); db.refresh(row); return {column.name: getattr(row, column.name) for column in row.__table__.columns}


@app.get("/api/shipments/{shipment_id}/route")
def get_route(shipment_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    tenant_shipment(db, shipment_id, user)
    row = db.query(models.Route).filter(models.Route.shipment_id == shipment_id).first()
    if not row: return None
    data = {column.name: getattr(row, column.name) for column in row.__table__.columns}; data["path_json"] = json.loads(row.path_json); return data


@app.post("/api/shipments/{shipment_id}/route")
def set_route(shipment_id: str, data: RouteIn, user=Depends(require_write), db: Session = Depends(get_db)):
    shipment = db.query(models.Shipment).filter(models.Shipment.id == shipment_id).first()
    if not shipment: raise HTTPException(404, "运单不存在")
    ensure_tenant(shipment, user); row = db.query(models.Route).filter(models.Route.shipment_id == shipment_id).first() or models.Route(shipment_id=shipment_id)
    values = data.model_dump(); values["path_json"] = json.dumps([point.model_dump() for point in data.path_json], ensure_ascii=False)
    for key, value in values.items(): setattr(row, key, value)
    db.add(row); services.add_shipment_event(db, shipment_id, "route", "设置路线", "已更新规划路线", user.id); db.commit(); db.refresh(row)
    return get_route(shipment_id, user, db)


@app.get("/api/shipments/{shipment_id}/compliance/summary")
def compliance_summary(shipment_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    shipment = db.query(models.Shipment).filter(models.Shipment.id == shipment_id).first()
    if not shipment: raise HTTPException(404, "运单不存在")
    ensure_tenant(shipment, user); return services.compliance_summary(db, shipment)


@app.get("/api/shipments/{shipment_id}/compliance/report", response_class=HTMLResponse)
def compliance_report(shipment_id: str, token: str = Query(default=""), authorization: str = Header(default=""), db: Session = Depends(get_db)):
    access_token = bearer(authorization) or token
    if access_token == ADMIN_TOKEN:
        tenant = db.query(models.Tenant).filter(models.Tenant.code == "demo", models.Tenant.enabled.is_(True)).first()
        if not tenant:
            raise HTTPException(401, "用户令牌无效或租户已停用")
        user = SimpleNamespace(id=None, username="legacy-admin", role="admin", tenant_id=tenant.id)
    else:
        user = db.query(models.User).join(models.Tenant).filter(
            models.User.api_token == access_token,
            models.User.enabled.is_(True),
            models.Tenant.enabled.is_(True),
        ).first()
        if not user:
            raise HTTPException(401, "用户令牌无效或缺失")
    shipment = db.query(models.Shipment).filter(models.Shipment.id == shipment_id).first()
    if not shipment:
        raise HTTPException(404, "运单不存在")
    ensure_tenant(shipment, user)
    summary = services.compliance_summary(db, shipment)
    summary_json = json.dumps(summary, ensure_ascii=False, sort_keys=True)
    existing = db.query(models.ComplianceReport).filter(
        models.ComplianceReport.shipment_id == shipment.id,
        models.ComplianceReport.generated_by == user.id,
        models.ComplianceReport.summary_json == summary_json,
    ).first()
    if not existing:
        db.add(models.ComplianceReport(shipment_id=shipment.id, summary_json=summary_json, generated_by=user.id))
        db.commit()
    return HTMLResponse(services.compliance_html(shipment, summary))


@app.get("/api/notifications")
def notifications(channel: Optional[str] = None, unread_only: bool = False, user=Depends(auth_user), db: Session = Depends(get_db)):
    query = db.query(models.Notification).filter(models.Notification.tenant_id == user.tenant_id)
    if channel: query = query.filter(models.Notification.channel == channel)
    if unread_only: query = query.filter(models.Notification.read.is_(False))
    return [{column.name: getattr(row, column.name) for column in row.__table__.columns} for row in query.order_by(desc(models.Notification.id)).limit(500).all()]


@app.post("/api/notifications/{notification_id}/read")
def read_notification(notification_id: int, user=Depends(auth_user), db: Session = Depends(get_db)):
    row = db.query(models.Notification).filter(models.Notification.id == notification_id, models.Notification.tenant_id == user.tenant_id).first()
    if not row: raise HTTPException(404, "通知不存在")
    row.read = True; row.read_at = models._now(); db.commit(); return {"ok": True}


@app.get("/api/devices/{device_id}/config")
def get_config(device_id: str, _: models.Device = Depends(auth_device_or_user), db: Session = Depends(get_db)):
    device = db.query(models.Device).filter(models.Device.id == device_id).first()
    job = db.query(models.DeviceConfigJob).filter(models.DeviceConfigJob.device_id == device_id, models.DeviceConfigJob.status == "pending").order_by(desc(models.DeviceConfigJob.version)).first()
    try: current = json.loads(device.config or "{}")
    except ValueError: current = {}
    return {"device_id": device_id, "current_version": device.applied_config_version, "target_version": job.version if job else device.config_version, "pending": bool(job), "config": json.loads(job.config_json) if job else {key: value for key, value in current.items() if key in services.CONFIG_KEYS}}


@app.post("/api/devices/{device_id}/config-jobs")
def create_config_job(device_id: str, data: DeviceConfigJobIn, user=Depends(require_write), db: Session = Depends(get_db)):
    device = db.query(models.Device).filter(models.Device.id == device_id).first()
    if not device: raise HTTPException(404, "设备不存在")
    ensure_tenant(device, user); unknown = set(data.config) - services.CONFIG_KEYS
    if unknown: raise HTTPException(422, f"配置包含非白名单字段：{', '.join(sorted(unknown))}")
    version = (device.config_version or 0) + 1; device.config_version = version
    db.query(models.DeviceConfigJob).filter(
        models.DeviceConfigJob.device_id == device_id,
        models.DeviceConfigJob.status == "pending",
    ).update({"status": "failed", "message": "已被新版本配置替代", "acknowledged_at": models._now()})
    row = models.DeviceConfigJob(device_id=device_id, version=version, config_json=json.dumps(data.config, ensure_ascii=False), created_by=user.id)
    db.add(row); commit_or_conflict(db, "配置版本冲突"); db.refresh(row); return {"id": row.id, "device_id": device_id, "version": version, "status": row.status, "config": data.config}


@app.post("/api/devices/{device_id}/config/ack")
def config_ack(device_id: str, data: DeviceConfigAckIn, device: models.Device = Depends(auth_target_device), db: Session = Depends(get_db)):
    row = db.query(models.DeviceConfigJob).filter(models.DeviceConfigJob.device_id == device_id, models.DeviceConfigJob.version == data.version).first()
    if not row: raise HTTPException(404, "配置任务不存在")
    if row.status == "applied":
        return {"ok": True, "status": row.status, "version": data.version, "duplicate": True}
    if row.status == "failed" and not data.success:
        return {"ok": True, "status": row.status, "version": data.version, "duplicate": True}
    if row.status != "pending":
        raise HTTPException(409, "配置任务已终结")
    row.status = "applied" if data.success else "failed"
    row.message = data.message
    row.acknowledged_at = models._now()
    if data.success and data.version >= (device.applied_config_version or 0):
        device.applied_config_version = data.version
        device.config = row.config_json
    db.commit()
    return {"ok": True, "status": row.status, "version": data.version, "duplicate": False}


@app.get("/api/alerts", response_model=list[AlertOut])
def alerts(device_id: Optional[str] = None, shipment_id: Optional[str] = None, ack: Optional[bool] = None, active: Optional[bool] = None, limit: int = Query(100, ge=1, le=1000), user=Depends(auth_user), db: Session = Depends(get_db)):
    query = db.query(models.Alert).join(models.Device).filter(models.Device.tenant_id == user.tenant_id)
    for field, value in ((models.Alert.device_id, device_id), (models.Alert.shipment_id, shipment_id), (models.Alert.ack, ack), (models.Alert.active, active)):
        if value is not None: query = query.filter(field == value)
    return [AlertOut(**{key: getattr(row, key) for key in AlertOut.model_fields}) for row in query.order_by(desc(models.Alert.ts)).limit(limit).all()]


@app.post("/api/alerts/{alert_id}/ack")
def ack_alert(alert_id: int, user=Depends(require_write), db: Session = Depends(get_db)):
    row = db.query(models.Alert).join(models.Device).filter(models.Alert.id == alert_id, models.Device.tenant_id == user.tenant_id).first()
    if not row: raise HTTPException(404, "告警不存在")
    row.ack = True; db.commit(); return {"ok": True}


@app.post("/api/devices/{device_id}/geofence", response_model=GeofenceOut)
def set_geofence(device_id: str, data: GeofenceIn, user=Depends(require_write), db: Session = Depends(get_db)):
    tenant_device(db, device_id, user)
    row = models.Geofence(device_id=device_id, **data.model_dump()); db.add(row); db.commit(); db.refresh(row); return GeofenceOut(device_id=device_id, **{key: getattr(row, key) for key in GeofenceIn.model_fields}, id=row.id)


@app.get("/api/devices/{device_id}/geofence", response_model=list[GeofenceOut])
def get_geofence(device_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    tenant_device(db, device_id, user)
    return [GeofenceOut(device_id=device_id, **{key: getattr(row, key) for key in GeofenceIn.model_fields}, id=row.id) for row in db.query(models.Geofence).filter(models.Geofence.device_id == device_id).all()]


@app.get("/api/overview")
def overview(user=Depends(auth_user), db: Session = Depends(get_db)):
    now = services.now_ms()
    cutoff = now - DEVICE_OFFLINE_SECONDS * 1000
    devices = db.query(models.Device).filter(models.Device.tenant_id == user.tenant_id).all()
    device_ids = [row.id for row in devices]
    active_query = db.query(models.Alert).filter(models.Alert.active.is_(True))
    if device_ids:
        active_query = active_query.filter(models.Alert.device_id.in_(device_ids))
    else:
        active_query = active_query.filter(models.Alert.id == -1)
    active = active_query.all()
    batteries = [row.last_battery_pct for row in devices if row.last_battery_pct is not None]
    latest_rows = []
    if device_ids:
        # 单次查询取每个设备最新一条遥测（PostgreSQL DISTINCT ON），避免 N+1。
        latest_rows = (
            db.query(models.Telemetry)
            .filter(models.Telemetry.device_id.in_(device_ids))
            .order_by(models.Telemetry.device_id, desc(models.Telemetry.ts))
            .distinct(models.Telemetry.device_id)
            .all()
        )
    temperatures = [row.temp for row in latest_rows if row.temp is not None]
    humidities = [row.humidity for row in latest_rows if row.humidity is not None]
    telemetry_query = db.query(models.Telemetry).filter(models.Telemetry.ts >= now - 86400000)
    if device_ids:
        telemetry_query = telemetry_query.filter(models.Telemetry.device_id.in_(device_ids))
    else:
        telemetry_query = telemetry_query.filter(models.Telemetry.id == -1)
    return {
        "generated_at": now,
        "online_threshold_seconds": DEVICE_OFFLINE_SECONDS,
        "devices": {
            "total": len(devices),
            "online": sum(bool(row.last_seen_at and row.last_seen_at >= cutoff) for row in devices),
            "offline": sum(not bool(row.last_seen_at and row.last_seen_at >= cutoff) for row in devices),
        },
        "alerts": {
            "active": len(active),
            "unacknowledged": sum(not row.ack for row in active),
            "critical_active": sum(row.severity == "critical" for row in active),
        },
        "telemetry": {"last_24h": telemetry_query.count()},
        "environment": {
            "latest_temp_avg": round(sum(temperatures) / len(temperatures), 2) if temperatures else None,
            "latest_humidity_avg": round(sum(humidities) / len(humidities), 2) if humidities else None,
        },
        "power": {
            "latest_battery_avg": round(sum(batteries) / len(batteries), 2) if batteries else None,
            "low_count": sum(value <= 20 for value in batteries),
            "critical_count": sum(value <= 10 for value in batteries),
        },
    }


# ============================ 资产管理（G1） ============================
def ensure_asset(db, asset_id, user):
    """按资产 ID 取本租户资产，跨租户或不存在返回 404。"""
    row = db.query(models.Asset).filter(models.Asset.id == asset_id, models.Asset.tenant_id == user.tenant_id).first()
    if not row:
        raise HTTPException(404, "资产不存在")
    return row


@app.post("/api/assets", response_model=AssetOut)
def create_asset(data: AssetIn, user=Depends(require_write), db: Session = Depends(get_db)):
    """登记资产（演示：名称/类型/所属/位置/备注）。"""
    asset_id = "ASSET-" + secrets.token_hex(4).upper()
    location = data.location.model_dump(exclude_none=True) if data.location else {}
    row = models.Asset(
        id=asset_id, tenant_id=user.tenant_id, name=data.name,
        asset_type=data.asset_type, owner=data.owner,
        location=json.dumps(location, ensure_ascii=False),
        meta=json.dumps(data.meta or {}, ensure_ascii=False),
    )
    db.add(row); commit_or_conflict(db, "资产创建失败"); db.refresh(row)
    return services.asset_out(db, row)


@app.get("/api/assets")
def list_assets(status: Optional[str] = None, asset_type: Optional[str] = None, user=Depends(auth_user), db: Session = Depends(get_db)):
    """资产台账列表（支持状态/类型筛选）；status 为动态计算值 online/offline/alarm。"""
    query = db.query(models.Asset).filter(models.Asset.tenant_id == user.tenant_id)
    if asset_type:
        query = query.filter(models.Asset.asset_type == asset_type)
    rows = query.order_by(models.Asset.created_at.desc()).all()
    items = [services.asset_out(db, r) for r in rows]
    if status:
        items = [it for it in items if it["status"] == status]
    stats = {
        "total": len(items),
        "online": sum(it["status"] == "online" for it in items),
        "offline": sum(it["status"] == "offline" for it in items),
        "alarm": sum(it["status"] == "alarm" for it in items),
    }
    return {"items": items, "stats": stats}


@app.get("/api/assets/{asset_id}", response_model=AssetOut)
def get_asset(asset_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    return services.asset_out(db, ensure_asset(db, asset_id, user))


@app.put("/api/assets/{asset_id}", response_model=AssetOut)
def update_asset(asset_id: str, data: AssetUpdateIn, user=Depends(require_write), db: Session = Depends(get_db)):
    row = ensure_asset(db, asset_id, user)
    if data.name is not None:
        if not data.name.strip():
            raise HTTPException(422, "资产名称不能为空")
        row.name = data.name
    if data.asset_type is not None:
        row.asset_type = data.asset_type
    if data.owner is not None:
        row.owner = data.owner
    if data.location is not None:
        loc = data.location.model_dump(exclude_none=True)
        if loc:
            try:
                old = json.loads(row.location or "{}")
            except ValueError:
                old = {}
            old.update(loc)
            row.location = json.dumps(old, ensure_ascii=False)
    if data.meta is not None:
        row.meta = json.dumps(data.meta, ensure_ascii=False)
    db.commit(); db.refresh(row)
    return services.asset_out(db, row)


@app.delete("/api/assets/{asset_id}")
def delete_asset(asset_id: str, user=Depends(require_write), db: Session = Depends(get_db)):
    row = ensure_asset(db, asset_id, user)
    db.delete(row); db.commit()
    return {"ok": True, "id": asset_id}


@app.post("/api/assets/{asset_id}/bind-device", response_model=AssetOut)
def bind_asset_device(asset_id: str, data: BindDeviceAssetIn, user=Depends(require_write), db: Session = Depends(get_db)):
    """把本租户的物理追踪设备绑定到资产；绑定后设备上报自动刷新资产位置。"""
    row = ensure_asset(db, asset_id, user)
    device = db.query(models.Device).filter(models.Device.id == data.device_id, models.Device.tenant_id == user.tenant_id).first()
    if not device:
        raise HTTPException(404, "目标设备不存在或不属于当前租户")
    row.device_id = device.id
    db.commit(); db.refresh(row)
    return services.asset_out(db, row)


@app.websocket("/api/devices/{device_id}/stream")
async def stream(ws: WebSocket, device_id: str, token: str = ""):
    db = SessionLocal()
    device = db.query(models.Device).join(models.Tenant).filter(
        models.Device.id == device_id,
        models.Device.status == "active",
        models.Tenant.enabled.is_(True),
    ).first()
    user = db.query(models.User).join(models.Tenant).filter(
        models.User.api_token == token,
        models.User.enabled.is_(True),
        models.Tenant.enabled.is_(True),
    ).first() if token else None
    legacy_tenant = db.query(models.Tenant).filter(models.Tenant.code == "demo", models.Tenant.enabled.is_(True)).first() if token == ADMIN_TOKEN else None
    allowed = bool(device and (
        token == device.token
        or (legacy_tenant and legacy_tenant.id == device.tenant_id)
        or (user and user.tenant_id == device.tenant_id)
    ))
    db.close()
    if not allowed: await ws.close(code=1008); return
    await ws.accept(); queue = asyncio.Queue(); SUBS.setdefault(device_id, set()).add(queue)
    if device_id in LATEST: await ws.send_json(LATEST[device_id])
    try:
        while True: await ws.send_json(await queue.get())
    except WebSocketDisconnect: pass
    finally: SUBS.get(device_id, set()).discard(queue)


@app.get("/api/health")
def health():
    return {"service": "asset-tracker-cloud", "status": "ok"}


STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
INDEX_HTML = os.path.join(STATIC_DIR, "index.html")
LANDING_HTML = os.path.join(STATIC_DIR, "landing.html")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def landing():
    if os.path.isfile(LANDING_HTML):
        return FileResponse(LANDING_HTML)
    return FileResponse(INDEX_HTML) if os.path.isfile(INDEX_HTML) else {"service": "asset-tracker-cloud", "status": "ok", "docs": "/docs"}


@app.get("/dashboard")
def dashboard():
    return FileResponse(INDEX_HTML) if os.path.isfile(INDEX_HTML) else {"service": "asset-tracker-cloud", "status": "ok", "docs": "/docs"}


@app.get("/assets")
def assets_page():
    """极简资产台账管理页。"""
    p = os.path.join(STATIC_DIR, "assets.html")
    return FileResponse(p) if os.path.isfile(p) else {"error": "assets.html 不存在"}


# ============================ 定位功能对比（EG800Z） ============================
def _positioning_sample_out(row):
    try: cell = json.loads(row.cell or "{}")
    except ValueError: cell = {}
    try: wifi_aps = json.loads(row.wifi_aps or "[]")
    except ValueError: wifi_aps = []
    try: gnss = json.loads(row.gnss or "{}")
    except ValueError: gnss = {}
    try: methods = json.loads(row.methods or "[]")
    except ValueError: methods = []
    return {"id": row.id, "device_id": row.device_id, "tenant_id": row.tenant_id,
            "ts": row.ts, "cell": cell, "wifi_aps": wifi_aps, "gnss": gnss,
            "methods": methods, "created_at": row.created_at}


@app.post("/api/positioning/ingest")
def positioning_ingest(payload: PositioningIn, device: models.Device = Depends(auth_device), db: Session = Depends(get_db)):
    """EG800Z 上报一次定位对比采集（设备令牌鉴权）。"""
    if payload.device_id != device.id:
        raise HTTPException(403, "上报设备与令牌不匹配")
    sample = models.PositioningSample(
        device_id=device.id, tenant_id=device.tenant_id, ts=payload.ts,
        cell=json.dumps(payload.cell or {}, ensure_ascii=False),
        wifi_aps=json.dumps(payload.wifi_aps or [], ensure_ascii=False),
        gnss=json.dumps(payload.gnss or {}, ensure_ascii=False),
        methods=json.dumps([m.model_dump() for m in payload.methods], ensure_ascii=False),
    )
    db.add(sample)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise
    db.commit(); db.refresh(sample)
    return {"ok": True, "id": sample.id}


@app.get("/api/positioning/samples", response_model=list[PositioningSampleOut])
def positioning_samples(device_id: str, hours: int = Query(24, ge=1, le=2160),
                        from_ts: Optional[int] = None, to_ts: Optional[int] = None,
                        limit: int = Query(500, ge=1, le=5000),
                        user=Depends(auth_user), db: Session = Depends(get_db)):
    """按设备查询定位对比采样（用户鉴权，限本租户）。"""
    dev = db.query(models.Device).filter(models.Device.id == device_id, models.Device.tenant_id == user.tenant_id).first()
    if not dev:
        raise HTTPException(404, "设备不存在")
    start, end = time_range(hours, from_ts, to_ts)
    rows = db.query(models.PositioningSample).filter(
        models.PositioningSample.device_id == device_id,
        models.PositioningSample.ts >= start, models.PositioningSample.ts <= end,
    ).order_by(desc(models.PositioningSample.ts)).limit(limit).all()
    return [_positioning_sample_out(r) for r in rows]


@app.get("/api/positioning/stats", response_model=PositioningStatsOut)
def positioning_stats(device_id: str, hours: int = Query(24, ge=1, le=2160),
                      user=Depends(auth_user), db: Session = Depends(get_db)):
    """聚合各定位方法的启动速度(TTF)/成功率/置信度范围统计。"""
    dev = db.query(models.Device).filter(models.Device.id == device_id, models.Device.tenant_id == user.tenant_id).first()
    if not dev:
        raise HTTPException(404, "设备不存在")
    start, end = time_range(hours)
    rows = db.query(models.PositioningSample).filter(
        models.PositioningSample.device_id == device_id,
        models.PositioningSample.ts >= start, models.PositioningSample.ts <= end,
    ).all()
    stats: dict[str, dict] = {}
    for r in rows:
        try: methods = json.loads(r.methods or "[]")
        except ValueError: methods = []
        for m in methods:
            method = m.get("method")
            if not method:
                continue
            s = stats.setdefault(method, {"samples": 0, "success": 0, "ttf": [], "acc": []})
            s["samples"] += 1
            if m.get("ok"):
                s["success"] += 1
            if m.get("ttf_ms") is not None:
                s["ttf"].append(m["ttf_ms"])
            if m.get("accuracy") is not None:
                s["acc"].append(m["accuracy"])
    out = []
    for method, s in stats.items():
        ttf, acc = s["ttf"], s["acc"]
        out.append({
            "method": method,
            "samples": s["samples"],
            "success": s["success"],
            "success_rate": round(s["success"] / s["samples"], 4) if s["samples"] else None,
            "avg_ttf_ms": round(sum(ttf) / len(ttf)) if ttf else None,
            "min_ttf_ms": min(ttf) if ttf else None,
            "max_ttf_ms": max(ttf) if ttf else None,
            "avg_accuracy": round(sum(acc) / len(acc), 2) if acc else None,
            "min_accuracy": round(min(acc), 2) if acc else None,
            "max_accuracy": round(max(acc), 2) if acc else None,
        })
    return {"device_id": device_id, "from_ts": start, "to_ts": end, "methods": out}


# ============================ 资产维保记录（主流资产系统标配） ============================
def ensure_maintenance(db, mid, asset):
    """按维保记录 ID 取本资产记录，跨资产或不存在返回 404。"""
    row = db.query(models.Maintenance).filter(
        models.Maintenance.id == mid, models.Maintenance.asset_id == asset.id
    ).first()
    if not row:
        raise HTTPException(404, "维保记录不存在")
    return row


@app.get("/api/assets/{asset_id}/maintenances", response_model=list[MaintenanceOut])
def list_maintenances(asset_id: str, user=Depends(auth_user), db: Session = Depends(get_db)):
    """资产维保/维修/年检/保险/证照记录列表（按下次到期升序）。"""
    asset = ensure_asset(db, asset_id, user)
    rows = db.query(models.Maintenance).filter(
        models.Maintenance.asset_id == asset.id
    ).order_by(models.Maintenance.next_due_at.is_(None), models.Maintenance.next_due_at.asc()).all()
    return [_maintenance_out(r) for r in rows]


@app.post("/api/assets/{asset_id}/maintenances", response_model=MaintenanceOut)
def create_maintenance(asset_id: str, data: MaintenanceIn, user=Depends(require_write), db: Session = Depends(get_db)):
    """新增一条维保记录。"""
    ensure_asset(db, asset_id, user)
    row = models.Maintenance(
        asset_id=asset_id, record_type=data.record_type, title=data.title,
        done_at=data.done_at, next_due_at=data.next_due_at, cost=data.cost, note=data.note,
    )
    db.add(row); commit_or_conflict(db, "维保记录创建失败"); db.refresh(row)
    return _maintenance_out(row)


@app.put("/api/assets/{asset_id}/maintenances/{mid}", response_model=MaintenanceOut)
def update_maintenance(asset_id: str, mid: int, data: MaintenanceUpdateIn, user=Depends(require_write), db: Session = Depends(get_db)):
    """编辑维保记录（字段均可选）。"""
    asset = ensure_asset(db, asset_id, user)
    row = ensure_maintenance(db, mid, asset)
    for f in ("record_type", "title", "done_at", "next_due_at", "cost", "note"):
        v = getattr(data, f)
        if v is not None:
            setattr(row, f, v)
    db.commit(); db.refresh(row)
    return _maintenance_out(row)


@app.delete("/api/assets/{asset_id}/maintenances/{mid}")
def delete_maintenance(asset_id: str, mid: int, user=Depends(require_write), db: Session = Depends(get_db)):
    """删除维保记录。"""
    asset = ensure_asset(db, asset_id, user)
    row = ensure_maintenance(db, mid, asset)
    db.delete(row); db.commit()
    return {"ok": True, "id": mid}


def _maintenance_out(row) -> dict:
    return {
        "id": row.id, "asset_id": row.asset_id, "record_type": row.record_type,
        "title": row.title, "done_at": row.done_at, "next_due_at": row.next_due_at,
        "cost": row.cost, "note": row.note, "created_at": row.created_at,
    }


# ============================ 运营报表统计（主流系统标配） ============================
@app.get("/api/reports/summary")
def reports_summary(days: int = Query(7, ge=1, le=90), user=Depends(auth_user), db: Session = Depends(get_db)):
    """跨时间维度运营统计：设备在线率、轨迹量、报警分布、资产状态、停留热点。

    用于报表中心页，补充原 /api/overview 缺少的「趋势/分布」视角。
    """
    now = services.now_ms()
    cutoff = now - DEVICE_OFFLINE_SECONDS * 1000
    win = now - days * 86400000

    devices = db.query(models.Device).filter(models.Device.tenant_id == user.tenant_id).all()
    device_ids = [d.id for d in devices]
    online = sum(bool(d.last_seen_at and d.last_seen_at >= cutoff) for d in devices)
    total = len(devices)

    # 轨迹量：近 N 天点数
    tel_q = db.query(func.count(models.Telemetry.id))
    if device_ids:
        tel_q = tel_q.filter(models.Telemetry.device_id.in_(device_ids))
    else:
        tel_q = tel_q.filter(models.Telemetry.id == -1)
    telemetry_count = tel_q.filter(models.Telemetry.ts >= win).scalar() or 0

    # 报警分布（近 N 天）：按类型 + 按严重度
    alert_q = db.query(models.Alert).filter(models.Alert.ts >= win)
    if device_ids:
        alert_q = alert_q.filter(models.Alert.device_id.in_(device_ids))
    else:
        alert_q = alert_q.filter(models.Alert.id == -1)
    alerts_window = alert_q.all()
    by_type: dict[str, int] = defaultdict(int)
    by_severity: dict[str, int] = defaultdict(int)
    for a in alerts_window:
        by_type[a.type] = by_type.get(a.type, 0) + 1
        by_severity[a.severity] = by_severity.get(a.severity, 0) + 1
    active_q = db.query(models.Alert).filter(models.Alert.active.is_(True))
    active_q = active_q.filter(models.Alert.device_id.in_(device_ids)) if device_ids else active_q.filter(models.Alert.id == -1)
    active_alerts = active_q.all()
    unack = sum(not a.ack for a in active_alerts)
    critical_active = sum(a.severity == "critical" for a in active_alerts)

    # 资产状态分布
    assets = db.query(models.Asset).filter(models.Asset.tenant_id == user.tenant_id).all()
    asset_stat = {"total": len(assets), "online": 0, "offline": 0, "alarm": 0}
    for a in assets:
        asset_stat[services.asset_status(db, a)] += 1

    # 活跃设备排行：近 N 天上报点数 Top5（Telemetry 地址为分离列，改用设备聚合）。
    top_dev_q = db.query(
        models.Telemetry.device_id, func.count(models.Telemetry.id).label("cnt")
    ).filter(models.Telemetry.ts >= win)
    top_dev_q = top_dev_q.filter(models.Telemetry.device_id.in_(device_ids)) if device_ids else top_dev_q.filter(models.Telemetry.id == -1)
    top_dev_q = top_dev_q.group_by(models.Telemetry.device_id).order_by(func.count(models.Telemetry.id).desc()).limit(5).all()
    top_devices = [{"device_id": r.device_id, "points": r.cnt} for r in top_dev_q]

    # 维保即将到期（30 天内）提醒
    due_cut = now + 30 * 86400000
    due_soon = []
    for a in assets:
        recs = db.query(models.Maintenance).filter(
            models.Maintenance.asset_id == a.id,
            models.Maintenance.next_due_at.isnot(None),
            models.Maintenance.next_due_at <= due_cut,
        ).all()
        for r in recs:
            due_soon.append({"asset_id": a.id, "asset_name": a.name, "record_type": r.record_type,
                             "title": r.title, "next_due_at": r.next_due_at})

    return {
        "generated_at": now,
        "window_days": days,
        "devices": {"total": total, "online": online, "offline": total - online,
                    "online_rate": round(online / total, 4) if total else 0},
        "telemetry": {"window_points": telemetry_count},
        "alerts": {"window_total": len(alerts_window), "active": len(active_alerts),
                   "unacknowledged": unack, "critical_active": critical_active,
                   "by_type": dict(by_type), "by_severity": dict(by_severity)},
        "assets": asset_stat,
        "top_devices": top_devices,
        "maintenance_due_soon": due_soon,
    }


# ============================ 数据导出（CSV，主流系统标配） ============================
def _csv_stream(header: list[str], rows: list[list]):
    """生成带 BOM 的 CSV 行迭代器，便于 Excel 正确打开中文。"""
    yield "﻿" + ",".join(header) + "\n"
    for r in rows:
        cells = []
        for c in r:
            s = "" if c is None else str(c)
            if any(ch in s for ch in (",", '"', "\n")):
                s = '"' + s.replace('"', '""') + '"'
            cells.append(s)
        yield ",".join(cells) + "\n"


@app.get("/api/export/track")
def export_track(device_id: str, days: int = Query(7, ge=1, le=90),
                 user=Depends(auth_user), db: Session = Depends(get_db)):
    """导出单设备轨迹为 CSV（时间/经纬度/地址/温湿度/电量/运动状态）。"""
    dev = db.query(models.Device).filter(
        models.Device.id == device_id, models.Device.tenant_id == user.tenant_id
    ).first()
    if not dev:
        raise HTTPException(404, "设备不存在")
    start = services.now_ms() - days * 86400000
    rows = db.query(models.Telemetry).filter(
        models.Telemetry.device_id == device_id, models.Telemetry.ts >= start
    ).order_by(models.Telemetry.ts.asc()).all()
    data = []
    for r in rows:
        data.append([r.ts, r.lat, r.lon, r.source, r.temp, r.humidity,
                     r.battery_pct, r.motion_state])
    return StreamingResponse(
        _csv_stream(["ts", "lat", "lon", "source", "temp", "humidity", "battery_pct", "motion_state"], data),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="track_{device_id}_{days}d.csv"'},
    )


@app.get("/api/export/alerts")
def export_alerts(days: int = Query(30, ge=1, le=365),
                 user=Depends(auth_user), db: Session = Depends(get_db)):
    """导出报警记录为 CSV（近 N 天，本租户）。"""
    start = services.now_ms() - days * 86400000
    q = db.query(models.Alert).filter(models.Alert.ts >= start)
    devices = db.query(models.Device).filter(models.Device.tenant_id == user.tenant_id).all()
    device_ids = [d.id for d in devices]
    q = q.filter(models.Alert.device_id.in_(device_ids)) if device_ids else q.filter(models.Alert.id == -1)
    rows = q.order_by(models.Alert.ts.desc()).all()
    data = [[a.ts, a.device_id, a.type, a.severity, a.message, a.ack, a.active] for a in rows]
    return StreamingResponse(
        _csv_stream(["ts", "device_id", "type", "severity", "message", "ack", "active"], data),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="alerts_{days}d.csv"'},
    )


@app.get("/api/export/assets")
def export_assets(user=Depends(auth_user), db: Session = Depends(get_db)):
    """导出资产台账为 CSV（含动态状态）。"""
    rows = db.query(models.Asset).filter(models.Asset.tenant_id == user.tenant_id).all()
    data = []
    for a in rows:
        try: meta = json.loads(a.meta or "{}")
        except ValueError: meta = {}
        data.append([a.id, a.name, a.asset_type, a.owner, a.device_id,
                     services.asset_status(db, a), a.last_seen, meta.get("remark", "")])
    return StreamingResponse(
        _csv_stream(["asset_id", "name", "asset_type", "owner", "device_id", "status", "last_seen", "remark"], data),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="assets.csv"'},
    )


@app.get("/reports")
def reports_page():
    """运营报表中心（统计概览 + 数据导出 + 维保到期提醒）。"""
    p = os.path.join(STATIC_DIR, "reports.html")
    return FileResponse(p) if os.path.isfile(p) else {"error": "reports.html 不存在"}


@app.get("/positioning")
def positioning_page():
    """定位功能对比页（WiFi / 基站 / GNSS 三方性能对照）。"""
    p = os.path.join(STATIC_DIR, "positioning.html")
    return FileResponse(p) if os.path.isfile(p) else {"error": "positioning.html 不存在"}
