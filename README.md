# 物流资产追踪平台 · Arduino UNO Q
# Logistics Asset Tracking Platform · Arduino UNO Q

> **中文文档** → [README.zh-CN.md](./README.zh-CN.md)  ｜  **English** → [README.en.md](./README.en.md)

> An end-to-end logistics / cold-chain / asset tracking system on **Arduino UNO Q**:
> edge sensing → cloud aggregation → Web / WeChat-mini-program / iOS·Android visualization.
> 基于 **Arduino UNO Q** 的端到端物流 / 冷链 / 资产追踪系统：边缘采集 → 云端汇聚 → 多端可视化。

---

## 30-Second Overview · 30 秒概览

| | |
|---|---|
| **Edge · 边缘端** | Arduino UNO Q（QRB2210 + STM32U585）：采集位置 / 温湿度 / 气压 / 三轴运动，WiFi 定位，断网补传 |
| **Cloud · 云端** | FastAPI + PostgreSQL/SQLite + Caddy（自动 TLS）。REST + WebSocket。 |
| **Clients · 客户端** | Web 仪表盘（Leaflet）· 微信小程序 · iOS/Android App（同一套 API） |
| **Live demo · 演示** | `https://tracker.smartcar.space`（Let's Encrypt 可信证书） |

---

## Repository Map · 目录结构

```
cloud-platform/         云端平台：FastAPI 后端 + Web 仪表盘 + Docker/Caddy 部署
asset-tracker-applab/   板端应用：Arduino UNO Q App Lab（Python MPU + STM32 sketch + Brick）
miniprogram/            微信小程序：设备列表 / 实时监控 / 轨迹回放 / 告警
README.zh-CN.md         中文完整文档
README.en.md            English documentation
```

---

## Highlights · 核心能力

- 实时定位（GNSS + WiFi 城市定位）、温湿度 / 气压监测、三轴运动状态识别（静止 / 运动 / 震动 / 倾斜）
- 运单管理、冷链温区合规报告、电子围栏越界告警、资产管理与维保
- 断网补传（幂等）、远程配置下发、多租户 RBAC
- 生产已加固：关闭 `/docs`、登录限流、HSTS/CSP/X-Frame-Options、摘除 Server 头

---

## Quick Start · 快速开始

```bash
cd cloud-platform/app
python3 -m venv .venv && source .venv/bin/activate
pip install -r ../requirements.txt
export ADMIN_TOKEN=change-me-admin SEED_DEMO=1
uvicorn main:app --host 0.0.0.0 --port 8000
# 看板: http://127.0.0.1:8000   API 文档: http://127.0.0.1:8000/docs
```

详见 [中文文档](./README.zh-CN.md) / [English](./README.en.md)。

---

## License · 许可证

[MIT](./LICENSE) © 2026 Zhang Rui
