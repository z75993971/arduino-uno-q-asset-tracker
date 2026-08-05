# 资产追踪微信小程序

微信小程序客户端，调用云端 REST API + WebSocket 实时推送，覆盖设备列表、实时监控、轨迹回放、告警记录四个页面。后期可平滑迁移为 iOS / Android 独立 App（同一套云端 REST/WS 接口）。

## 接入说明

1. 在 `app.js` 中修改 `globalData`：
   - `baseUrl`：云端地址（**生产已切到 `https://tracker.smartcar.space`，Let's Encrypt 可信证书，wss 自动适配**）
   - `adminToken`：对应云端环境变量 `ADMIN_TOKEN` 的管理兜底令牌（⚠️ 打包后任何人可反编译提取，正式生产应改用登录态 api_token + 业务后端代理，令牌不下发客户端）
   - `deviceToken`：演示设备令牌（对应云端 `SEED_DEMO=1` 创建的 `UNOQ-DEMO-001`，用于未登录时实时流）
2. 用微信开发者工具打开本目录即可预览（开发阶段 `setting.urlCheck:false` 已关闭域名校验）。
3. 真机调试/发布需在微信公众平台配置合法域名（见下方「部署到微信」）。

## 部署到微信

> 微信小程序无法像 Web 那样「部署到服务器」，必须经由**微信开发者工具**上传代码包到微信公众平台，再提交审核/发布。本环境未安装开发者工具、且无真实 AppID，故上传步骤需你在本地完成。

前置条件：
- 安装 [微信开发者工具](https://developers.weixin.qq.com/miniprogram/dev/devtools/download.html)
- 在 [微信公众平台](https://mp.weixin.qq.com) 注册小程序，拿到真实 **AppID**

步骤：
1. 把 `project.config.json` 里的 `"appid": "touch-your-appid"` 改成你的真实 AppID。
2. 微信开发者工具 → 导入项目 → 选择本 `miniprogram` 目录 → 填 AppID → 导入。
3. 顶部「上传」→ 填版本号（如 `1.0.0`）与备注 → 上传。（若用 CI 命令行上传需放上传密钥 `private.<appid>.key`，本地可视化上传无需。）
4. 公众平台 → 开发管理 → 开发设置 → **服务器域名** 配置：
   - request 合法域名：`https://tracker.smartcar.space`
   - socket 合法域名：`wss://tracker.smartcar.space`
   - uploadFile / downloadFile 合法域名：如用到再填（当前未用）
5. 公众平台 → 版本管理 → 提审 → 发布。

> 注：开发工具里的模拟器/真机预览因 `urlCheck:false` 可直接连生产；但**体验版/正式版必须完成第 4 步域名配置**，否则 request/wss 会被微信拦截。

## 页面

| 页面 | 路径 | 说明 |
|------|------|------|
| 设备列表 | `pages/devices` | 设备清单，点击进入监控 |
| 实时监控 | `pages/live` | WebSocket 实时温湿度/气压/运动状态/位置 |
| 轨迹回放 | `pages/track` | 原生地图折线，支持 6h/24h/3d 切换 |
| 告警记录 | `pages/alerts` | 温度/湿度/震动/倾斜/围栏越界告警，下拉刷新 |

## 云端接口契约

与 `cloud-platform` 严格对齐（嵌套结构）：

- `GET /api/devices` → `[{id,name,type}]`
- `GET /api/devices/{id}/latest` → `{device_id,ts,location:{lat,lon,accuracy,source},env:{temp,humidity,pressure},imu:{...},motion:{state,confidence}}`
- `GET /api/devices/{id}/track?hours=` → `{device_id,points:[{ts,lat,lon}]}`
- `GET /api/alerts?device_id=` → `[{id,device_id,type,severity,message,value,ts,ack}]`
- `WS /api/devices/{id}/stream?token=` → 实时推送上述 latest 结构（支持管理员令牌或设备令牌）

> 注：当前后端仅含「管理员令牌 + 设备令牌」两种鉴权，适合 demo 与管理后台。生产小程序应增设「用户/租户」体系，由业务后端代理云平台，令牌不下发到客户端。
