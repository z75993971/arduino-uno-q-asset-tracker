# -*- coding: utf-8 -*-
"""物流资产追踪平台 SQLAlchemy 数据模型。"""
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, Column, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint

from db import Base


def _now():
    return datetime.now(timezone.utc).isoformat()


class Tenant(Base):
    __tablename__ = "tenants"
    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(String(40), default=_now)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(256), nullable=False)
    api_token = Column(String(128), unique=True, nullable=False, index=True)
    role = Column(String(16), default="viewer", nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(String(40), default=_now)


class Asset(Base):
    """资产实体：给物理设备（Device）赋予业务身份（名称/类型/所属/位置）。

    约定：
      - id 形如 ASSET-XXXXXXXX，租户内唯一；
      - device_id 关联绑定的物理追踪设备（Device.id），可空（登记后未绑定）；
      - location 存储 JSON：{lat, lng, addr, floor}；
      - meta 存储 JSON：备注、扩展字段；
      - status（online/offline/alarm）不落库，由最近上报与告警动态计算（见 services.asset_status）。
    """
    __tablename__ = "assets"
    id = Column(String(64), primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String(128), default="")
    asset_type = Column(String(32), default="portable", nullable=False)  # vehicle/portable/fixed
    owner = Column(String(128), default="")
    last_seen = Column(BigInteger, nullable=True, index=True)
    location = Column(Text, default="{}", nullable=False)  # {lat, lng, addr, floor}
    meta = Column(Text, default="{}", nullable=False)
    device_id = Column(String(64), nullable=True, index=True)  # 绑定的 Device.id
    created_at = Column(String(40), default=_now)


class TemperatureProfile(Base):
    __tablename__ = "temperature_profiles"
    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    min_temp = Column(Float, nullable=False)
    max_temp = Column(Float, nullable=False)
    description = Column(String(256), default="")
    enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(String(40), default=_now)
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_temperature_profile_tenant_name"),)


class Device(Base):
    __tablename__ = "devices"
    id = Column(String(64), primary_key=True)
    name = Column(String(128), default="")
    type = Column(String(32), default="parcel")
    token = Column(String(128), unique=True, index=True)
    config = Column(Text, default="{}")
    last_seen_at = Column(BigInteger, nullable=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True, index=True)
    status = Column(String(32), default="active", nullable=False)
    config_version = Column(Integer, default=1, nullable=False)
    applied_config_version = Column(Integer, default=0, nullable=False)
    last_battery_pct = Column(Float, nullable=True)
    estimated_runtime_hours = Column(Float, nullable=True)
    created_at = Column(String(40), default=_now)


class Shipment(Base):
    __tablename__ = "shipments"
    id = Column(String(64), primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    shipment_no = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), default="")
    status = Column(String(24), default="draft", nullable=False, index=True)
    origin = Column(String(256), default="")
    destination = Column(String(256), default="")
    temperature_profile_id = Column(Integer, ForeignKey("temperature_profiles.id"), nullable=True)
    temperature_profile_snapshot = Column(Text, default="{}", nullable=False)
    planned_start_ts = Column(BigInteger, nullable=True)
    planned_end_ts = Column(BigInteger, nullable=True)
    started_ts = Column(BigInteger, nullable=True)
    delivered_ts = Column(BigInteger, nullable=True)
    completed_ts = Column(BigInteger, nullable=True)
    cancelled_ts = Column(BigInteger, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(String(40), default=_now)
    updated_at = Column(String(40), default=_now)


class ShipmentDeviceBinding(Base):
    __tablename__ = "shipment_device_bindings"
    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), nullable=False, index=True)
    device_id = Column(String(64), ForeignKey("devices.id"), nullable=False, index=True)
    active = Column(Boolean, default=True, nullable=False, index=True)
    bound_ts = Column(BigInteger, nullable=False)
    unbound_ts = Column(BigInteger, nullable=True)
    created_at = Column(String(40), default=_now)
    __table_args__ = (
        Index("ix_binding_device_active", "device_id", "active"),
        Index("uq_binding_active_device", "device_id", unique=True, sqlite_where=(active.is_(True)), postgresql_where=(active.is_(True))),
    )


class ShipmentEvent(Base):
    __tablename__ = "shipment_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), nullable=False, index=True)
    event_type = Column(String(48), nullable=False, index=True)
    title = Column(String(128), nullable=False)
    detail = Column(Text, default="")
    ts = Column(BigInteger, nullable=False, index=True)
    operator_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(String(40), default=_now)


class Handover(Base):
    __tablename__ = "handovers"
    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), nullable=False, index=True)
    handover_type = Column(String(48), nullable=False)
    from_party = Column(String(128), nullable=False)
    to_party = Column(String(128), nullable=False)
    signed_by = Column(String(128), default="")
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    notes = Column(Text, default="")
    ts = Column(BigInteger, nullable=False, index=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(String(40), default=_now)


class Route(Base):
    __tablename__ = "routes"
    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), unique=True, nullable=False, index=True)
    path_json = Column(Text, default="[]", nullable=False)
    deviation_threshold_m = Column(Float, default=500.0, nullable=False)
    deviation_dwell_seconds = Column(Integer, default=300, nullable=False)
    stationary_threshold_m = Column(Float, default=30.0, nullable=False)
    stationary_dwell_seconds = Column(Integer, default=1800, nullable=False)
    updated_at = Column(String(40), default=_now)


class Telemetry(Base):
    __tablename__ = "telemetry"
    __table_args__ = (
        Index("ix_telemetry_device_ts", "device_id", "ts"),
        UniqueConstraint("device_id", "event_id", name="uq_telemetry_device_event_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(128), nullable=True)
    device_id = Column(String(64), ForeignKey("devices.id"), index=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), nullable=True, index=True)
    ts = Column(BigInteger, index=True)
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    accuracy = Column(Float, nullable=True)
    source = Column(String(32), nullable=True)
    temp = Column(Float, nullable=True)
    humidity = Column(Float, nullable=True)
    pressure = Column(Float, nullable=True)
    ax = Column(Float, nullable=True)
    ay = Column(Float, nullable=True)
    az = Column(Float, nullable=True)
    motion_state = Column(String(16), nullable=True)
    motion_conf = Column(Float, nullable=True)
    battery_pct = Column(Float, nullable=True)
    battery_voltage = Column(Float, nullable=True)
    charging = Column(Boolean, nullable=True)
    estimated_runtime_hours = Column(Float, nullable=True)
    created_at = Column(String(40), default=_now)


class Alert(Base):
    __tablename__ = "alerts"
    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String(64), ForeignKey("devices.id"), index=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), nullable=True, index=True)
    type = Column(String(32))
    severity = Column(String(16), default="warning")
    message = Column(String(256))
    value = Column(String(64), nullable=True)
    ts = Column(BigInteger, index=True)
    ack = Column(Boolean, default=False)
    active_key = Column(String(128), nullable=True, index=True)
    active = Column(Boolean, default=True, nullable=False)
    opened_ts = Column(BigInteger, nullable=True)
    last_seen_ts = Column(BigInteger, nullable=True)
    resolved_ts = Column(BigInteger, nullable=True)
    occurrences = Column(Integer, default=1, nullable=False)
    created_at = Column(String(40), default=_now)


class Geofence(Base):
    __tablename__ = "geofences"
    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String(64), ForeignKey("devices.id"), index=True)
    name = Column(String(128), default="围栏")
    lat = Column(Float)
    lon = Column(Float)
    radius_m = Column(Float, default=500.0)
    fence_type = Column(String(24), default="circle", nullable=False)
    trigger_mode = Column(String(24), default="both", nullable=False)
    dwell_timeout_seconds = Column(Integer, default=0, nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(String(40), default=_now)


class GeofenceEvent(Base):
    __tablename__ = "geofence_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    geofence_id = Column(Integer, ForeignKey("geofences.id"), nullable=False, index=True)
    device_id = Column(String(64), ForeignKey("devices.id"), nullable=False, index=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), nullable=True, index=True)
    event_type = Column(String(16), nullable=False)
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    distance_m = Column(Float, nullable=True)
    ts = Column(BigInteger, nullable=False, index=True)
    created_at = Column(String(40), default=_now)


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), nullable=True, index=True)
    alert_id = Column(Integer, ForeignKey("alerts.id"), nullable=True, index=True)
    channel = Column(String(24), default="in_app", nullable=False)
    status = Column(String(24), default="pending", nullable=False)
    title = Column(String(128), nullable=False)
    content = Column(Text, nullable=False)
    read = Column(Boolean, default=False, nullable=False)
    created_at = Column(String(40), default=_now)
    read_at = Column(String(40), nullable=True)


class DeviceConfigJob(Base):
    __tablename__ = "device_config_jobs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String(64), ForeignKey("devices.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    config_json = Column(Text, nullable=False)
    status = Column(String(24), default="pending", nullable=False, index=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(String(40), default=_now)
    acknowledged_at = Column(String(40), nullable=True)
    message = Column(String(256), default="")
    __table_args__ = (UniqueConstraint("device_id", "version", name="uq_device_config_version"),)


class ComplianceReport(Base):
    __tablename__ = "compliance_reports"
    id = Column(Integer, primary_key=True, autoincrement=True)
    shipment_id = Column(String(64), ForeignKey("shipments.id"), nullable=False, index=True)
    report_type = Column(String(24), default="html", nullable=False)
    summary_json = Column(Text, nullable=False)
    generated_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    generated_at = Column(String(40), default=_now)


class Maintenance(Base):
    """资产维保记录：保养/维修/年检/保险/证照等全生命周期记录。

    约定：
      - 与 Asset 一对多关联（asset_id）；
      - record_type 取值：maintenance(保养)/repair(维修)/inspection(年检)/insurance(保险)/cert(证照)；
      - done_at 为实际完成时间戳(ms)，可空（计划未执行）；
      - next_due_at 为下次到期时间戳(ms)，用于「即将到期」提醒；
      - cost 为费用(元)，可空。
    """
    __tablename__ = "maintenances"
    id = Column(Integer, primary_key=True, autoincrement=True)
    asset_id = Column(String(64), ForeignKey("assets.id"), nullable=False, index=True)
    record_type = Column(String(24), default="maintenance", nullable=False)
    title = Column(String(128), default="", nullable=False)
    done_at = Column(BigInteger, nullable=True)
    next_due_at = Column(BigInteger, nullable=True)
    cost = Column(Float, nullable=True)
    note = Column(Text, default="", nullable=False)
    created_at = Column(String(40), default=_now)


class PositioningSample(Base):
    """定位功能对比采样：每次采集的 WiFi/基站/GNSS 各方法定位结果 + 原始采集数据。

    设计要点：
      - 一次采集（EG800Z 上报）对应一行；
      - cell/wifi_aps/gnss 为原始采集（CELL ID、AP、卫星数等），用于「信息对应」；
      - methods 为各定位方法(wifi/cell/gnss)的定位结果、耗时(TTF)、成功率、精度，
        供前端对比「启动速度 / 定位成功率 / 置信度范围」。
    """
    __tablename__ = "positioning_samples"
    __table_args__ = (
        Index("ix_positioning_device_ts", "device_id", "ts"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String(64), ForeignKey("devices.id"), index=True, nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    ts = Column(BigInteger, index=True, nullable=False)        # 上报时间戳(ms)
    cell = Column(Text, default="{}", nullable=False)          # 基站小区信息(JSON)
    wifi_aps = Column(Text, default="[]", nullable=False)      # WiFi AP 列表(JSON)
    gnss = Column(Text, default="{}", nullable=False)          # GNSS 信息预留(JSON)
    methods = Column(Text, default="[]", nullable=False)       # 各方法定位结果(JSON)
    created_at = Column(String(40), default=_now)
