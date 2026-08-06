# Logistics Asset Tracking Platform · Arduino UNO Q

> An end-to-end logistics / cold-chain / asset tracking system built on **Arduino UNO Q**:
> edge sensing → cloud aggregation → multi-client visualization.
> One codebase serves a **Web dashboard, a WeChat mini program, and iOS / Android apps** (same REST / WebSocket API).

[中文文档 →](./README.zh-CN.md)

---

## 1. Overview

This repository contains the full source of the "Logistics Asset Tracking Platform", organized into three modules:

| Module | Directory | Description |
|--------|-----------|-------------|
| **Cloud platform** | [`cloud-platform/`](./cloud-platform) | FastAPI backend + Web dashboard (landing page, live board, compliance report). One-click Docker deploy. |
| **Edge app** | [`asset-tracker-applab/`](./asset-tracker-applab) | Arduino UNO Q (App Lab) edge program: sensor collection, WiFi positioning, offline store-and-forward. |
| **WeChat mini program** | [`miniprogram/`](./miniprogram) | Four pages: device list / live monitor / track replay / alerts. |

The system runs stably at the production domain **`https://tracker.smartcar.space`** (Let's Encrypt trusted certificate) and serves as a reference self-hosting implementation.

**Typical use case**: mount a UNO Q on cargo / cold-chain boxes / equipment to report location, temperature/humidity, pressure, and 3-axis motion in real time; operators view live tracks, cold-chain compliance, geofence breaches, and alerts from the Web or the mini program.

---

## 2. Features

- **Real-time positioning**: outdoor GNSS (optional Qwiic module) + indoor / urban WiFi positioning (onboard WiFi + Amap / beacondb).
- **Environment monitoring**: temperature, humidity, pressure (BME280 and similar Qwiic sensors).
- **Motion-state recognition**: from 3-axis acceleration — *stationary / moving / shock (drop/impact) / tilt (package toppled)*.
- **Battery estimation**: model-based runtime estimate when no hardware fuel gauge is present.
- **Shipment management**: shipment CRUD, status transitions, device binding, handover records, route planning.
- **Cold-chain compliance**: temperature curves + zone compliance checks, auto-generated compliance summary and HTML report.
- **Geofencing**: circular fences (Haversine check) with breach alerts.
- **Alert center**: temperature / humidity / shock / tilt / geofence alerts, with ack and notifications.
- **Asset management**: asset profiles, device binding, maintenance records.
- **Offline store-and-forward**: edge writes to a local outbox when offline; idempotent replay on reconnect keyed by `event_id`.
- **Remote configuration**: cloud pushes thresholds / sampling rate as jobs; edge acks.
- **Multi-client**: REST + WebSocket live push; Web / mini program / App share the same API.
- **Multi-tenant**: tenant + user model with RBAC.

---

## 3. Architecture

```mermaid
flowchart TB
    subgraph Edge["Edge · Arduino UNO Q"]
        MCU["STM32U585 (sketch.ino)\nQwiic reads IMU+BME280+GNSS"]
        MPU["QRB2210 Linux (Python)\ncollect→motion→locate→report"]
        BR["Bridge RPC\nMCU <-> MPU"]
        MCU <--> BR <--> MPU
    end

    subgraph Cloud["Cloud · tracker.smartcar.space"]
        Caddy["Caddy reverse proxy\nHTTPS / TLS / security headers / gzip"]
        API["FastAPI backend\nREST + WebSocket"]
        DB[("PostgreSQL / SQLite\ntelemetry·devices·shipments·assets")]
        Caddy --> API --> DB
    end

    subgraph Clients["Clients"]
        Web["Web dashboard\n(OpenStreetMap)"]
        Mini["WeChat mini program"]
        App["iOS / Android App"]
    end

    MPU -- "HTTPS /api/ingest\nBearer device token" --> Caddy
    Caddy --> Clients
    Clients -- "REST / WS\nBearer admin token" --> Caddy
```

**Data flow**: edge Python pulls sensors from STM32 over Bridge → motion recognition + WiFi positioning → `POST /api/ingest` → backend stores and evaluates alerts / geofence → clients pull live data over REST / WebSocket.

---

## 4. Tech Stack

| Layer | Technology |
|-------|------------|
| Cloud backend | FastAPI (async), SQLAlchemy 2.0, Uvicorn, Paho-MQTT (optional) |
| Cloud frontend | Vanilla HTML/CSS/JS + Leaflet (OpenStreetMap, no key needed), WebSocket |
| Reverse proxy | Caddy 2 (auto TLS, gzip, security headers, static caching) |
| Database | PostgreSQL (prod) / SQLite (local / dev) |
| Edge MPU | Python 3 (QRB2210 Debian), Requests, Paho-MQTT |
| Edge MCU | Arduino sketch (STM32U585), exposing `get_imu/get_env/get_gps/get_status` over Bridge RPC |
| Mini program | Native WeChat mini program (WXML / WXSS / JS) |

---

## 5. Repository Layout

```
.
├── cloud-platform/            # Cloud platform
│   ├── app/                  # FastAPI app (main.py / models.py / schemas.py / services.py / db.py / alerts.py / ingest.py)
│   │   └── static/           # Frontend: landing.html, index.html (board), reports.html, positioning.html, assets.html
│   ├── deploy/               # deploy: docker-compose.yml, Caddyfile, simulator-config.json
│   ├── Dockerfile
│   └── requirements.txt
├── asset-tracker-applab/     # Edge app (Arduino UNO Q · App Lab)
│   ├── app.yaml              # App Lab manifest
│   ├── sketch/               # STM32 firmware (Qwiic sensors + Bridge)
│   ├── python/               # MPU side: main / sensors / motion / cloud / geolocate / config.json
│   └── bricks/wifi_bt_proxy/ # WiFi positioning Brick
├── miniprogram/              # WeChat mini program
│   ├── app.js / app.json / app.wxss
│   ├── pages/                # devices / live / track / alerts / profile / compliance / handover
│   └── utils/api.js          # API wrapper
└── README.*                  # Docs
```

---

## 6. Quick Start (Local Dev)

No real hardware needed — use the built-in simulator to run the full pipeline.

```bash
# 1) Start the cloud (SQLite + demo device)
cd cloud-platform/app
python3 -m venv .venv && source .venv/bin/activate
pip install -r ../requirements.txt
export ADMIN_TOKEN=change-me-admin
export SEED_DEMO=1                 # auto-creates demo device UNOQ-DEMO-001 (default token demo-token-123, dev/demo only)
uvicorn main:app --host 0.0.0.0 --port 8000

# 2) Start the device simulator (another terminal)
cd ../..                          # repo root
python3 cloud-platform/app/simulator.py   # or the project's script

# 3) Open the dashboard
#    Debug board:  http://127.0.0.1:8000        (connect with ADMIN_TOKEN)
#    API docs:     http://127.0.0.1:8000/docs
```

> The debug board pushes live data over WebSocket (admin token). Maps use OpenStreetMap — no API key required.

---

## 7. Deployment

### 7.1 Cloud (Docker Compose + Caddy)

```bash
# 1) Prepare .env (use a strong random ADMIN_TOKEN in prod, point DATABASE_URL at PostgreSQL)
cd cloud-platform/deploy
cat > .env <<'EOF'
ADMIN_TOKEN=<strong-random-string>
SEED_DEMO=1
CORS_ORIGINS=https://your-domain.com
MQTT_URL=
DATABASE_URL=postgresql+psycopg2://user:pass@db:5432/asset_tracker
EOF

# 2) Bring up (api + db + simulator + proxy)
docker compose --env-file .env up -d

# 3) Caddy (bundled) auto-issues a Let's Encrypt cert. Open Tencent Cloud SG to 443
#    (tls-alpn-01 needs only 443 to issue; allow 80 too if you want http→https redirect).
```

- Hardening already applied in prod: `/docs` and `/openapi.json` disabled by default; per-IP login rate limiting (brute-force protection); site-wide HSTS / CSP / X-Frame-Options headers; `Server` header stripped.
- After editing backend code: `docker compose --env-file .env up -d api` (api bind-mounts the source dir, so no image rebuild needed).

### 7.2 Edge (Arduino UNO Q · App Lab)

1. Import `asset-tracker-applab/` (or re-zip: `cd asset-tracker-applab && zip -r ../asset-tracker-applab.zip .`) into App Lab.
2. Before importing, fill in your own backend address and device token in `asset-tracker-applab/python/config.json`: `cloud.http_endpoint` (e.g. `https://your-platform.example.com/api/ingest`) and `cloud.api_token` (the token obtained after creating a device on your platform). The repo ships `CHANGE_ME_*` placeholders — **replace them before importing**, otherwise reporting will fail.
3. Optionally set `amap_api_key` (Amap Web-service key) for real WiFi geolocation; without it, location falls back to simulation.
4. **Hardware reality**: UNO Q has no onboard IMU / temp-humidity / pressure sensor — attach Qwiic modules (LSM6DSOX, BME280, …) to the Qwiic port. With no sensor detected it auto-enters simulation mode; **plug in and it auto-switches to real data, no code change**.

### 7.3 WeChat Mini Program

> A mini program can't be "deployed to a server" — it must be uploaded via **WeChat DevTools** to the public platform → review → release.

1. Change `"appid": "touch-your-appid"` in `miniprogram/project.config.json` to your real AppID.
2. WeChat DevTools → Import Project → select the `miniprogram/` dir → enter AppID.
3. Top "Upload" → enter a version → upload.
4. Public platform → Dev Settings → **Server Domains**:
   - request legal domain: `https://tracker.smartcar.space`
   - socket legal domain: `wss://tracker.smartcar.space`
5. Version Management → Submit for review → Release.

> ⚠️ `miniprogram/app.js` `adminToken` is a placeholder `CHANGE_ME_ADMIN_TOKEN` in this open-source release.
> In real production **do not** ship the admin token to clients — use "login → api_token + backend proxy" instead.

---

## 8. API Reference (Core)

Auth: device telemetry uses a **device token** (`Authorization: Bearer <device token>`); management / query endpoints use an **admin token** or the post-login `api_token`.

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/auth/login` | Username/password login, returns `api_token` |
| POST | `/api/auth/change-password` | Change password (auth required) |
| POST | `/api/ingest` | **Device telemetry ingestion** (core entry) |
| POST | `/api/devices/register` | Device registration |
| GET | `/api/devices` | Device list |
| GET | `/api/devices/{id}/latest` | Latest telemetry |
| GET | `/api/devices/{id}/history?hours=24` | History |
| GET | `/api/devices/{id}/track?hours=24` | Track points |
| GET | `/api/alerts` | Alert list |
| POST | `/api/alerts/{id}/ack` | Acknowledge alert |
| GET/POST | `/api/devices/{id}/geofence` | Get / set geofence |
| GET | `/api/overview` | Dashboard overview |
| GET/POST | `/api/shipments` | Shipment management |
| GET/POST | `/api/assets` | Asset management |
| WS | `/api/devices/{id}/stream?token=` | Live push (admin or device token) |
| GET | `/api/health` | Health check |

Full contract in `cloud-platform/app/schemas.py` (strict schema, `extra="forbid"` — extra fields are rejected with 422).

---

## 9. Security Notes

This repository **contains no production secrets**:

- Excluded: `.asset-tracker-admin-token`, all `*.env`, `*.pem/*.key`, all `*.db/*.sqlite`, `.venv`, `__pycache__`.
- Mini-program `adminToken` / `deviceToken` and edge `config.json`'s `api_token` all ship as `CHANGE_ME_*` placeholders; `tracker.smartcar.space` appears only as a sample "live demo deployment" domain, with no credentials for it in the repo.
- Deployment secrets (ADMIN_TOKEN, DB password, Caddy certs) live in the **server-side `.env` / mounted volumes**, never in the repo.

Production checklist:

1. Use a strong random `ADMIN_TOKEN`, and change the admin password via `/api/auth/change-password` ASAP (**never use the default `admin/admin123`**).
2. Proxy the cloud through your own backend for mini-program / App clients; don't ship tokens to clients.
3. Tencent Cloud SG should open only necessary ports (443 / optional 80 / 22 limited to your IP).
4. `/docs` is off by default; HSTS / CSP / X-Frame-Options headers and login rate limiting are enabled.

---

## 10. License

[MIT](./LICENSE) © 2026 Zhang Rui
