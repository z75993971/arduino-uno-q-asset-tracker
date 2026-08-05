# -*- coding: utf-8 -*-
"""Pydantic 请求与响应模型。"""
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LocationIn(StrictModel):
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lon: float = Field(ge=-180, le=180, allow_inf_nan=False)
    accuracy: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    source: Optional[str] = None
    address: Optional[str] = None


class EnvIn(StrictModel):
    temp: Optional[float] = Field(default=None, ge=-100, le=200, allow_inf_nan=False)
    humidity: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    pressure: Optional[float] = Field(default=None, gt=0, le=200000, allow_inf_nan=False)


class ImuIn(StrictModel):
    ax: Optional[float] = Field(default=None, ge=-1000, le=1000, allow_inf_nan=False)
    ay: Optional[float] = Field(default=None, ge=-1000, le=1000, allow_inf_nan=False)
    az: Optional[float] = Field(default=None, ge=-1000, le=1000, allow_inf_nan=False)


class MotionIn(StrictModel):
    state: Optional[str] = None
    confidence: Optional[float] = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    ax: Optional[float] = Field(default=None, ge=-1000, le=1000, allow_inf_nan=False)
    ay: Optional[float] = Field(default=None, ge=-1000, le=1000, allow_inf_nan=False)
    az: Optional[float] = Field(default=None, ge=-1000, le=1000, allow_inf_nan=False)
    accel_mag: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    dyn_mag: Optional[float] = Field(default=None, ge=-1000, le=1000, allow_inf_nan=False)
    variance: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    tilt_deg: Optional[float] = Field(default=None, ge=0, le=180, allow_inf_nan=False)


class PowerIn(StrictModel):
    battery_pct: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    battery_voltage: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    charging: Optional[bool] = None
    estimated_runtime_hours: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)


class SensorsIn(StrictModel):
    imu_present: Optional[bool] = None
    env_present: Optional[bool] = None


class TelemetryIn(StrictModel):
    device_id: str
    device_name: Optional[str] = ""
    event_id: Optional[str] = Field(default=None, max_length=128)
    ts: int = Field(gt=0)
    location: Optional[LocationIn] = None
    env: Optional[EnvIn] = None
    imu: Optional[ImuIn] = None
    motion: Optional[MotionIn] = None
    sensors: Optional[SensorsIn] = None
    power: Optional[PowerIn] = None


class DeviceOut(BaseModel):
    id: str
    name: str
    type: str
    token: Optional[str] = None
    created_at: Optional[str] = None
    last_seen_at: Optional[int] = None
    online: bool = False
    status: str = "active"
    tenant_id: Optional[int] = None
    config_version: int = 1
    applied_config_version: int = 0
    last_battery_pct: Optional[float] = None
    estimated_runtime_hours: Optional[float] = None


class LatestOut(BaseModel):
    device_id: str
    ts: Optional[int] = None
    location: Optional[dict] = None
    env: Optional[dict] = None
    imu: Optional[dict] = None
    motion: Optional[dict] = None
    power: Optional[dict] = None
    shipment_id: Optional[str] = None


class AlertOut(BaseModel):
    id: int
    device_id: str
    shipment_id: Optional[str] = None
    type: str
    severity: str
    message: str
    value: Optional[str] = None
    ts: int
    ack: bool
    active: bool = True
    opened_ts: Optional[int] = None
    last_seen_ts: Optional[int] = None
    resolved_ts: Optional[int] = None
    occurrences: int = 1


class GeofenceIn(StrictModel):
    name: str = "围栏"
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lon: float = Field(ge=-180, le=180, allow_inf_nan=False)
    radius_m: float = Field(500.0, gt=0, allow_inf_nan=False)
    fence_type: Literal["circle"] = "circle"
    trigger_mode: Literal["enter", "exit", "both"] = "both"
    dwell_timeout_seconds: int = Field(0, ge=0)
    enabled: bool = True


class GeofenceOut(GeofenceIn):
    id: int
    device_id: str


class LoginIn(StrictModel):
    username: str
    password: str


class ChangePasswordIn(StrictModel):
    old_password: str
    new_password: str


class TemperatureProfileIn(StrictModel):
    name: str
    min_temp: float = Field(allow_inf_nan=False)
    max_temp: float = Field(allow_inf_nan=False)
    description: str = ""


class ShipmentIn(StrictModel):
    shipment_no: Optional[str] = None
    name: str = ""
    origin: str = ""
    destination: str = ""
    temperature_profile_id: Optional[int] = None
    planned_start_ts: Optional[int] = None
    planned_end_ts: Optional[int] = None


class ShipmentTransitionIn(StrictModel):
    status: str


class BindDeviceIn(StrictModel):
    device_id: str


class HandoverIn(StrictModel):
    handover_type: str
    from_party: str
    to_party: str
    signed_by: str = ""
    lat: Optional[float] = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    lon: Optional[float] = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    notes: str = ""
    ts: Optional[int] = None


class RoutePoint(StrictModel):
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lon: float = Field(ge=-180, le=180, allow_inf_nan=False)


class RouteIn(StrictModel):
    path_json: list[RoutePoint] = Field(min_length=1)
    deviation_threshold_m: float = Field(500.0, gt=0, allow_inf_nan=False)
    deviation_dwell_seconds: int = Field(300, ge=0)
    stationary_threshold_m: float = Field(30.0, ge=0, allow_inf_nan=False)
    stationary_dwell_seconds: int = Field(1800, ge=0)


class DeviceConfigJobIn(StrictModel):
    config: dict[str, Any]


class DeviceConfigAckIn(StrictModel):
    version: int = Field(ge=1)
    success: bool = True
    message: str = ""


class TenantIn(StrictModel):
    code: str
    name: str


class UserIn(StrictModel):
    username: str
    password: str
    role: str = "viewer"
    tenant_id: Optional[int] = None


class AssetLocationIn(StrictModel):
    lat: Optional[float] = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    lng: Optional[float] = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    addr: Optional[str] = None
    floor: Optional[str] = None


class AssetIn(StrictModel):
    """登记资产（演示用：名称/类型/所属/位置/备注）。"""
    name: str = Field(min_length=1, max_length=128)
    asset_type: str = Field(default="portable", pattern="^(vehicle|portable|fixed)$")
    owner: str = ""
    location: Optional[AssetLocationIn] = None
    meta: dict[str, Any] = Field(default_factory=dict)


class AssetUpdateIn(StrictModel):
    """编辑资产（字段均可选）。"""
    name: Optional[str] = Field(default=None, max_length=128)
    asset_type: Optional[str] = Field(default=None, pattern="^(vehicle|portable|fixed)$")
    owner: Optional[str] = None
    location: Optional[AssetLocationIn] = None
    meta: Optional[dict[str, Any]] = None


class BindDeviceAssetIn(StrictModel):
    """把物理追踪设备绑定到资产。"""
    device_id: str = Field(min_length=1)


class MaintenanceIn(StrictModel):
    """资产维保/维修/年检/保险/证照记录。"""
    record_type: str = Field(default="maintenance", pattern="^(maintenance|repair|inspection|insurance|cert)$")
    title: str = Field(min_length=1, max_length=128)
    done_at: Optional[int] = Field(default=None, gt=0)
    next_due_at: Optional[int] = Field(default=None, gt=0)
    cost: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    note: str = ""


class MaintenanceUpdateIn(StrictModel):
    """编辑维保记录（字段均可选）。"""
    record_type: Optional[str] = Field(default=None, pattern="^(maintenance|repair|inspection|insurance|cert)$")
    title: Optional[str] = Field(default=None, max_length=128)
    done_at: Optional[int] = Field(default=None, gt=0)
    next_due_at: Optional[int] = Field(default=None, gt=0)
    cost: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    note: Optional[str] = None


class MaintenanceOut(BaseModel):
    id: int
    asset_id: str
    record_type: str
    title: str
    done_at: Optional[int] = None
    next_due_at: Optional[int] = None
    cost: Optional[float] = None
    note: str = ""
    created_at: Optional[str] = None


class AssetOut(BaseModel):
    """资产响应（status 在线绿/离线灰/告警红，由服务端动态计算）。"""
    id: str
    tenant_id: Optional[int] = None
    name: str
    asset_type: str
    owner: str
    status: str = "offline"  # online / offline / alarm
    last_seen: Optional[int] = None
    location: dict = Field(default_factory=dict)
    meta: dict = Field(default_factory=dict)
    device_id: Optional[str] = None
    created_at: Optional[str] = None


class PositioningMethodIn(BaseModel):
    """单个定位方法的采样结果（用于对比启动速度/成功率/置信度）。"""
    method: str                          # wifi / cell / gnss
    lat: Optional[float] = None
    lon: Optional[float] = None
    accuracy: Optional[float] = None     # 置信度范围（精度半径，米）
    ttf_ms: Optional[int] = None         # 启动速度：本次定位耗时(ms)
    ok: bool = True                      # 是否成功定位
    coordsys: Optional[str] = None       # GCJ-02 / WGS-84
    address: Optional[str] = None
    detail: Optional[str] = None


class PositioningIn(BaseModel):
    """EG800Z 一次采集上报：原始采集（CELL ID / AP / 卫星）+ 各方法定位结果。"""
    device_id: str
    ts: int
    cell: Optional[dict] = None          # 基站小区信息（服务小区+邻区）
    wifi_aps: Optional[list] = None      # WiFi AP 列表 [{mac, rssi, channel}]
    gnss: Optional[dict] = None          # GNSS 信息预留 {sats, ...}
    methods: list[PositioningMethodIn] = Field(default_factory=list)


class PositioningSampleOut(BaseModel):
    id: int
    device_id: str
    tenant_id: Optional[int] = None
    ts: int
    cell: dict = Field(default_factory=dict)
    wifi_aps: list = Field(default_factory=list)
    gnss: dict = Field(default_factory=dict)
    methods: list = Field(default_factory=list)
    created_at: Optional[str] = None


class MethodStat(BaseModel):
    """单一定位方法的聚合统计。"""
    method: str
    samples: int = 0
    success: int = 0
    success_rate: Optional[float] = None
    avg_ttf_ms: Optional[float] = None
    min_ttf_ms: Optional[int] = None
    max_ttf_ms: Optional[int] = None
    avg_accuracy: Optional[float] = None
    min_accuracy: Optional[float] = None
    max_accuracy: Optional[float] = None


class PositioningStatsOut(BaseModel):
    device_id: str
    from_ts: int
    to_ts: int
    methods: list[MethodStat] = Field(default_factory=list)
