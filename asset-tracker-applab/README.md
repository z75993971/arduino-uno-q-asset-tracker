# 资产追踪（Arduino Uno Q · App Lab）

基于 Arduino UNO Q 的物流资产追踪边缘端：采集 **位置 / 温湿度 / 气压 / 运动状态(XYZ)**，
经 MQTT/HTTP 上报到腾讯云后端，供微信小程序 / iOS·Android App / Web 仪表盘查看。

## ⚠️ 硬件现实（必读）

**UNO Q 板载没有 IMU、温湿度计、气压计。** 必须外接 Qwiic 模块（插在板子 Qwiic 口，3.3V I2C）：

| 用途 | 推荐模块 | 接口 | 备注 |
|------|----------|------|------|
| 运动状态(XYZ) | SparkFun Qwiic IMU（LSM6DSOX） | Qwiic (Wire1) | 三轴加速度 + 三轴角速度 |
| 温湿度/气压 | BME280 / BME680 Qwiic 分线 | Qwiic (Wire1) | 温度/湿度/气压 |
| 定位（室外） | Qwiic GNSS（u-blox SAM-M10Q） | Qwiic (Wire1) | 可选；不接则走 WiFi 定位兜底 |
| 定位（室内/城市） | 板载 WiFi（已内置） | — | 复用 wifi_bt_proxy brick + 高德定位 |

> 固件在**未检测到传感器时自动进入模拟模式**，整条「采集→定位→上报→仪表盘」链路
> 先跑通。等模块到货插上 Qwiic 口即自动切换真实数据，**无需改代码**。

## 目录结构

```
asset-tracker-applab/
├── app.yaml                # App Lab 清单（声明 wifi_bt_proxy brick + 8080 端口）
├── sketch/
│   ├── sketch.ino          # MCU：Qwiic 读 IMU+BME280，Bridge 暴露 get_imu/get_env/get_gps
│   └── sketch.yaml         # 仅依赖 Wire 库
├── python/
│   ├── main.py             # 入口：采集→定位→运动识别→上报 + 本地仪表盘
│   ├── sensors.py          # 经 Bridge 拉取 MCU；无硬件本地模拟
│   ├── motion.py           # 运动状态识别（静止/运动中/震动/倾斜）
│   ├── cloud.py            # 云端上报（MQTT 优先 / HTTP 兜底）
│   ├── geolocate.py        # 高德/beacondb/Google WiFi 定位（复用已验证逻辑）
│   ├── config.json         # 设备ID / 云端地址 / 阈值 / 定位 Key
│   ├── requirements.txt    # paho-mqtt, requests
│   └── static/index.html   # 本地仪表盘（传感器卡片 + 高德地图轨迹）
└── bricks/wifi_bt_proxy/   # 已验证的 WiFi 定位 brick（companion 挂宿主 D-Bus）
```

## 运行

### 本地调试（Mac/Linux，无需板子）
```bash
cd python
python3 main.py          # 浏览器开 http://127.0.0.1:8080
```
本地无 Bridge 时走模拟数据；WiFi 定位需要板子 brick，本地 location 为 null（正常）。

### 上板（App Lab）
1. 用仓库根目录已打好的 `asset-tracker-applab.zip`（zip 根含 `app.yaml/python/sketch/bricks`，符合导入规范）。
2. Arduino App Lab → Import App → 导入该 zip。
3. **默认已对接生产**：`cloud.http_endpoint = https://tracker.smartcar.space/api/ingest`，
   设备 `UNOQ-DEMO-001` 的令牌 `demo-token-123` 已填好，导入即可上报。
4. （可选）填 `amap_api_key`（高德 Web 服务 Key）以启用真实 WiFi 地理定位；
   不填则位置走模拟兜底（`simulate.location: true`）。
5. 点 Run，浏览器打开 `http://<板名>.local:8080` 看本地仪表盘；生产看板在
   `https://tracker.smartcar.space/dashboard`。

## 云端接入（config.json → cloud）· 生产已配置
- `cloud.http_endpoint`：**已设为 `https://tracker.smartcar.space/api/ingest`**（Let's Encrypt 可信证书，板子 Debian CA 已信任）。
- `cloud.api_token`：**`demo-token-123`**，对应云端种子 demo 设备 `UNOQ-DEMO-001`（Bearer 校验设备身份）。
- `cloud.mqtt`：默认 `enabled:false`；如需低延迟可填腾讯云 EMQX broker，启用后 MQTT 优先、失败自动回退 HTTP。
- 上报负载严格遵循云端 `TelemetryIn` 契约（`device_id/ts/location/env/imu/motion/power/sensors`）；
  ⚠️ 后端 `extra="forbid"`，任何多余字段（如曾误加的 `power.source`）都会 **422 拒绝**，改负载务必对齐 `cloud-platform/app/schemas.py`。
- 断网时遥测写入 `data/outbox.json`（原子写、最多 5000 条），恢复后每轮补传 20 条，云端按 `event_id` 幂等去重。

## 运动状态识别（motion.py）
基于三轴加速度幅值（减去重力 1g 得动态分量）：
- **静止**：动态幅值方差 < 阈值
- **运动中**：方差 > 阈值（运输/搬运）
- **震动**：单帧动态幅值突增 > 冲击阈值（跌落/磕碰）
- **倾斜**：静置时朝向偏离重力方向 > 阈值（包装倾倒）

阈值在 `config.json` 的 `motion` 段可调。

## 监控指标 → 云端字段
| 指标 | 字段 | 单位 |
|------|------|------|
| 位置 | `location.lat/lon/accuracy` | GCJ-02(高德) |
| 温度 | `env.temp` | °C |
| 湿度 | `env.humidity` | % |
| 气压 | `env.pressure` | hPa |
| 运动 | `motion.state` | 静止/运动中/震动/倾斜 |
| 三轴 | `imu.ax/ay/az` | g |
