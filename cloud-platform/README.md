# 资产追踪云平台（FastAPI 后端）

腾讯云上的数据中枢：接收 Arduino 资产追踪设备上报的遥测，存储、判定告警与电子围栏，
向微信小程序 / iOS·Android App / Web 仪表盘提供 REST + WebSocket 接口。

## 技术栈
- FastAPI（异步 Web 框架）
- SQLAlchemy 2.0（ORM，SQLite 默认 / PostgreSQL 生产）
- Paho-MQTT（可选 MQTT 消费者）
- Uvicorn（ASGI 服务器）

## 本地运行（模拟数据，无需真实板子）

仓库根目录提供一键脚本 `run-all.sh`，会同时拉起云端与设备模拟器：

```bash
bash run-all.sh
# 云端调试看板:   http://127.0.0.1:8000   （管理员令牌 change-me-admin）
# 设备本地仪表盘: http://127.0.0.1:8080
# 云 API 文档:    http://127.0.0.1:8000/docs
```

脚本依赖的虚拟环境位于 `~/.workbuddy/binaries/python/envs/asset-cloud`（已装好 fastapi/uvicorn/sqlalchemy/paho-mqtt）。
若需手动启动：

```bash
cd cloud-platform/app
python3 -m venv .venv && source .venv/bin/activate
pip install -r ../requirements.txt
export ADMIN_TOKEN=change-me-admin
export SEED_DEMO=1                # 自动建演示设备（默认令牌 demo-token-123，仅本地/演示用）
uvicorn main:app --host 0.0.0.0 --port 8000
# 打开 http://localhost:8000 查看调试看板（浏览器免小程序即可看实时轨迹/温湿度/告警）
```

> 调试看板 `app/static/index.html` 通过 WebSocket（管理员令牌）实时推送，地图用 OpenStreetMap
> （免 API Key）。默认管理员令牌 `change-me-admin`，生产务必修改 `ADMIN_TOKEN`。

## 部署到腾讯云 CVM
1. CVM 装 Docker + Docker Compose（推荐 2C4G 起）。
2. 上传 `cloud-platform/` 目录，在 `deploy/` 下建 `.env`：
   ```
   ADMIN_TOKEN=强随机串
   SEED_DEMO=1
   MQTT_URL=              # 留空则不用 MQTT，仅 HTTP 接入
   DATABASE_URL=          # 留空用内置 SQLite；生产填 PostgreSQL
   ```
3. `cd deploy && docker compose up -d`。
4. 在腾讯云安全组放行 8000（API）、1883（MQTT，若启用）。
5. 建议前置 Nginx + HTTPS（小程序强制 HTTPS）。

## 设备接入
- **HTTP**：`POST /api/ingest`，Header `Authorization: Bearer <设备令牌>`，body 见 `TelemetryIn`。
- **MQTT**：发布到 `assets/<device_id>/telemetry`（JSON 同 HTTP body）。需先启用 EMQX 并填 `MQTT_URL`。

## 小程序 / App 接口
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/devices` | 设备列表（管理员） |
| GET | `/api/devices/{id}/latest` | 最新遥测 |
| GET | `/api/devices/{id}/history?hours=24` | 历史数据 |
| GET | `/api/devices/{id}/track?hours=24` | 轨迹点 |
| GET | `/api/alerts?device_id=&ack=` | 告警列表 |
| POST | `/api/alerts/{id}/ack` | 确认告警 |
| POST | `/api/devices/{id}/geofence` | 设置电子围栏 |
| GET | `/api/devices/{id}/geofence` | 查询围栏 |
| WS | `/api/devices/{id}/stream?token=` | 实时推送 |

> 除 `/api/ingest` 用设备令牌外，其余管理/查询接口用 `ADMIN_TOKEN`；小程序侧应经
> 你自己的业务后端代理（避免暴露管理员令牌），本服务也可加一层用户鉴权（JWT）后直连。

## 数据模型
- **Device**：设备（token 鉴权、config 存阈值）
- **Telemetry**：每条遥测（位置/温湿度/气压/三轴/运动状态）
- **Alert**：告警（temp/humidity/shock/tilt/geofence）
- **Geofence**：圆形电子围栏（lat/lon/radius_m）

## 告警与围栏逻辑（alerts.py）
- 温度越上下限 → critical；湿度越上限 → warning
- 运动状态 震动/倾斜 → warning
- 位置超出围栏半径（Haversine）→ warning
