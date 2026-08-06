# 物流资产追踪平台 · Arduino UNO Q

> 基于 **Arduino UNO Q** 的端到端物流 / 冷链 / 资产追踪系统：边缘端采集 → 云端汇聚 → 多端可视化。
> 一套代码同时覆盖 **Web 仪表盘、微信小程序、iOS / Android App（同一套 REST / WebSocket 接口）**。

[English documentation →](./README.en.md)

---

## 一、项目概述

本仓库是「物流资产追踪平台」的完整源码，包含三大模块：

| 模块 | 目录 | 说明 |
|------|------|------|
| **云端平台** | [`cloud-platform/`](./cloud-platform) | FastAPI 后端 + Web 仪表盘（落地页 + 实时看板 + 合规报告），Docker 一键部署 |
| **板端应用** | [`asset-tracker-applab/`](./asset-tracker-applab) | Arduino UNO Q（App Lab）边缘程序：采集传感器、WiFi 定位、断网补传 |
| **微信小程序** | [`miniprogram/`](./miniprogram) | 设备列表 / 实时监控 / 轨迹回放 / 告警记录 四页 |

整套系统已在生产域名 **`https://tracker.smartcar.space`**（Let's Encrypt 可信证书）稳定运行，可作为你自部署的参考实现。

**典型场景**：将 UNO Q 安装在货物 / 冷链箱 / 设备上，实时上报位置、温湿度、气压、三轴运动状态；运营人员通过 Web 或小程序查看实时轨迹、温区合规、围栏越界与告警。

---

## 二、功能特性

- **实时定位**：室外 GNSS（可选 Qwiic 模块）+ 室内 / 城市 WiFi 定位（板载 WiFi + 高德 / beacondb）。
- **环境监测**：温度、湿度、气压（BME280 等 Qwiic 传感器）。
- **运动状态识别**：基于三轴加速度，识别 *静止 / 运动中 / 震动（跌落磕碰）/ 倾斜（包装倾倒）*。
- **电量估算**：无硬件电量计时按模型估算续航。
- **运单管理**：运单 CRUD、状态流转、绑定设备、交接记录、路线规划。
- **冷链合规**：温度曲线与温区合规判定，自动生成合规摘要与 HTML 报告。
- **电子围栏**：圆形围栏（Haversine 判定），越界告警。
- **告警中心**：温度 / 湿度 / 震动 / 倾斜 / 围栏越界，支持确认（ack）与通知。
- **资产管理**：资产档案、绑定设备、维保记录。
- **断网补传**：边缘端离线写入本地 outbox，恢复后按 `event_id` 幂等补传。
- **远程配置**：云端下發设备阈值 / 采样率等任务，板端 ack。
- **多端接入**：REST + WebSocket 实时推送，Web / 小程序 / App 同源接口。
- **多租户**：租户 + 用户体系，RBAC。

---

## 三、系统架构

```mermaid
flowchart TB
    subgraph Edge["边缘端 · Arduino UNO Q"]
        MCU["STM32U585 (sketch.ino)\nQwiic 读 IMU+BME280+GNSS"]
        MPU["QRB2210 Linux (Python)\n采集→运动识别→定位→上报"]
        BR["Bridge RPC\nMCU ↔ MPU"]
        MCU <--> BR <--> MPU
    end

    subgraph Cloud["云端 · tracker.smartcar.space"]
        Caddy["Caddy 反向代理\nHTTPS / TLS / 安全头 / gzip"]
        API["FastAPI 后端\nREST + WebSocket"]
        DB[("PostgreSQL / SQLite\n遥测·设备·运单·资产")]
        Caddy --> API --> DB
    end

    subgraph Clients["客户端"]
        Web["Web 仪表盘\n(OpenStreetMap)"]
        Mini["微信小程序"]
        App["iOS / Android App"]
    end

    MPU -- "HTTPS /api/ingest\nBearer 设备令牌" --> Caddy
    Caddy --> Clients
    Clients -- "REST / WS\nBearer 管理令牌" --> Caddy
```

**数据流**：边缘 Python 经 Bridge 从 STM32 取传感器 → 运动识别 + WiFi 定位 → `POST /api/ingest` 上报 → 后端入库并判定告警 / 围栏 → 客户端经 REST / WebSocket 拉取实时数据。

---

## 四、技术栈

| 层 | 技术 |
|----|------|
| 云端后端 | FastAPI（异步）、SQLAlchemy 2.0、Uvicorn、Paho-MQTT（可选） |
| 云端前端 | 原生 HTML/CSS/JS + Leaflet（OpenStreetMap，免 Key）、WebSocket |
| 反向代理 | Caddy 2（自动 TLS、gzip、安全响应头、静态缓存） |
| 数据库 | PostgreSQL（生产）/ SQLite（本地 / 开发） |
| 边缘 MPU | Python 3（QRB2210 Debian）、Requests、Paho-MQTT |
| 边缘 MCU | Arduino sketch（STM32U585），经 Bridge RPC 暴露 `get_imu/get_env/get_gps/get_status` |
| 小程序 | 微信原生小程序（WXML / WXSS / JS） |

---

## 五、目录结构

```
.
├── cloud-platform/            # 云端平台
│   ├── app/                  # FastAPI 应用（main.py / models.py / schemas.py / services.py / db.py / alerts.py / ingest.py）
│   │   └── static/           # 前端：landing.html（落地页）、index.html（看板）、reports.html、positioning.html、assets.html
│   ├── deploy/               # 部署：docker-compose.yml、Caddyfile、simulator-config.json
│   ├── Dockerfile
│   └── requirements.txt
├── asset-tracker-applab/     # 板端应用（Arduino UNO Q · App Lab）
│   ├── app.yaml              # App Lab 清单
│   ├── sketch/               # STM32 固件（Qwiic 传感器 + Bridge）
│   ├── python/               # MPU 侧：main / sensors / motion / cloud / geolocate / config.json
│   └── bricks/wifi_bt_proxy/ # WiFi 定位 Brick
├── miniprogram/              # 微信小程序
│   ├── app.js / app.json / app.wxss
│   ├── pages/                # devices / live / track / alerts / profile / compliance / handover
│   └── utils/api.js          # 接口封装
└── README.*                  # 本文档
```

---

## 六、快速开始（本地开发）

无需真实板子，用内置模拟器即可跑通全链路。

```bash
# 1) 启动云端（SQLite + 演示设备）
cd cloud-platform/app
python3 -m venv .venv && source .venv/bin/activate
pip install -r ../requirements.txt
export ADMIN_TOKEN=change-me-admin
export SEED_DEMO=1                 # 自动建演示设备 UNOQ-DEMO-001（默认令牌 demo-token-123，仅用于本地/演示）
uvicorn main:app --host 0.0.0.0 --port 8000

# 2) 启动设备模拟器（另一终端）
cd ../..                          # 回到仓库根
python3 cloud-platform/app/simulator.py   # 或按项目脚本启动

# 3) 打开看板
#    调试看板:  http://127.0.0.1:8000        （用 ADMIN_TOKEN 连接）
#    API 文档:  http://127.0.0.1:8000/docs
```

> 调试看板通过 WebSocket（管理令牌）实时推送，地图用 OpenStreetMap，无需任何 API Key。

---

## 七、部署

### 7.1 云端部署（Docker Compose + Caddy）

```bash
# 1) 准备 .env（生产务必用强随机 ADMIN_TOKEN，并设 DATABASE_URL 指向 PostgreSQL）
cd cloud-platform/deploy
cat > .env <<'EOF'
ADMIN_TOKEN=<强随机串>
SEED_DEMO=1
CORS_ORIGINS=https://your-domain.com
MQTT_URL=
DATABASE_URL=postgresql+psycopg2://user:pass@db:5432/asset_tracker
EOF

# 2) 拉起（api + db + simulator + proxy）
docker compose --env-file .env up -d

# 3) 前置 Caddy（已内置）自动签发 Let's Encrypt 证书；腾讯云安全组放行 443（与 80 任选，
#    tls-alpn-01 仅需 443 即可签发）。如需 http→https 自动跳转，再放行 80。
```

- 生产已加固：默认关闭 `/docs`、`/openapi.json`；登录按 IP 限流（防暴破）；全站 HSTS / CSP / X-Frame-Options 等安全头；摘除 `Server` 头。
- 修改后端代码后：`docker compose --env-file .env up -d api`（api 已 bind 挂载源码目录，免重建镜像）。

### 7.2 板端部署（Arduino UNO Q · App Lab）

1. 用仓库根目录的 `asset-tracker-applab/`（或重新 `zip`：`cd asset-tracker-applab && zip -r ../asset-tracker-applab.zip .`）导入 App Lab。
2. 导入前请在 `asset-tracker-applab/python/config.json` 中填入你自己的后端地址与设备令牌：`cloud.http_endpoint`（如 `https://your-platform.example.com/api/ingest`）与 `cloud.api_token`（在平台创建设备后获得的令牌）。仓库内已用 `CHANGE_ME_*` 占位符，**请替换后再导入**，否则无法上报。
3. 可选填 `amap_api_key`（高德 Web 服务 Key）启用真实 WiFi 地理定位；不填则位置走模拟兜底。
4. **硬件现实**：UNO Q 板载无 IMU / 温湿度 / 气压计，需外接 Qwiic 模块（LSM6DSOX、BME280 等）插在 Qwiic 口；未检测到传感器时自动进入模拟模式，**插上即自动切换真实数据，无需改代码**。

### 7.3 微信小程序部署

> 小程序无法「部署到服务器」，须经**微信开发者工具**上传代码包到公众平台 → 提审 → 发布。

1. 把 `miniprogram/project.config.json` 的 `"appid": "touch-your-appid"` 改成你的真实 AppID。
2. 微信开发者工具 → 导入项目 → 选择 `miniprogram/` 目录 → 填 AppID。
3. 顶部「上传」→ 填版本号 → 上传。
4. 公众平台 → 开发设置 → **服务器域名**：
   - request 合法域名：`https://tracker.smartcar.space`
   - socket 合法域名：`wss://tracker.smartcar.space`
5. 版本管理 → 提审 → 发布。

> ⚠️ `miniprogram/app.js` 中的 `adminToken` 已在开源发布时置为占位符 `CHANGE_ME_ADMIN_TOKEN`。
> 正式生产**不要**把管理令牌下发到客户端，应通过「登录拿 api_token + 业务后端代理」实现。

---

## 八、API 接口参考（核心）

鉴权：设备上报用**设备令牌**（`Authorization: Bearer <设备令牌>`）；管理 / 查询接口用**管理令牌**或登录后 `api_token`。

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/auth/login` | 账号密码登录，返回 `api_token` |
| POST | `/api/auth/change-password` | 修改密码（需鉴权） |
| POST | `/api/ingest` | **设备遥测上报**（核心入口） |
| POST | `/api/devices/register` | 设备注册 |
| GET | `/api/devices` | 设备列表 |
| GET | `/api/devices/{id}/latest` | 最新遥测 |
| GET | `/api/devices/{id}/history?hours=24` | 历史数据 |
| GET | `/api/devices/{id}/track?hours=24` | 轨迹点 |
| GET | `/api/alerts` | 告警列表 |
| POST | `/api/alerts/{id}/ack` | 确认告警 |
| GET/POST | `/api/devices/{id}/geofence` | 查询 / 设置电子围栏 |
| GET | `/api/overview` | 总览看板数据 |
| GET/POST | `/api/shipments` | 运单管理 |
| GET/POST | `/api/assets` | 资产管理 |
| WS | `/api/devices/{id}/stream?token=` | 实时推送（管理 / 设备令牌均可） |
| GET | `/api/health` | 健康检查 |

完整契约见 `cloud-platform/app/schemas.py`（严格 schema，`extra="forbid"`，多余字段会被 422 拒绝）。

---

## 九、安全说明

本仓库**不含任何生产密钥**：

- 已排除：`.asset-tracker-admin-token`、所有 `*.env`、`*.pem/*.key`、所有 `*.db/*.sqlite`、`.venv`、`__pycache__`。
- 小程序 `adminToken` / `deviceToken` 与板端 `config.json` 的 `api_token` 均已置为 `CHANGE_ME_*` 占位符；`tracker.smartcar.space` 仅作为「在线演示部署」示例域名出现，仓库不含其任何凭据。
- 部署相关密钥（ADMIN_TOKEN、数据库密码、Caddy 证书）均在**服务器侧 `.env` / 挂载卷**，不进版本库。

部署 checklist（生产必做）：

1. 用强随机 `ADMIN_TOKEN`，并尽快通过 `/api/auth/change-password` 修改管理员密码（**切勿使用默认 `admin/admin123`**）。
2. 小程序 / App 端经业务后端代理云平台，令牌不下发客户端。
3. 腾讯云安全组仅放行必要端口（443 / 80 可选 / 22 限 IP）。
4. 前端已默认关闭 `/docs`，并启用 HSTS / CSP / X-Frame-Options 等安全头与登录限流。

---

## 十、许可证

[MIT](./LICENSE) © 2026 Zhang Rui
