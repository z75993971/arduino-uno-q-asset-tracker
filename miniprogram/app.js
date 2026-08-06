// 小程序全局配置
App({
  globalData: {
    // 生产环境后端地址（部署前请替换为你的域名，需 Let's Encrypt 等可信证书，wss 自动适配）
    baseUrl: 'https://your-platform.example.com',
    // 管理端兜底令牌（与云端 ADMIN_TOKEN 一致）。
    // ⚠️ 安全提醒：此令牌打包进小程序后任何人都可反编译提取，获得完全管理权限。
    // 正式生产建议改为「登录拿用户 api_token」为主，并经由业务后端代理云平台，令牌不下发到客户端。
    // 开源发布时统一用占位符，部署前请替换为你自己的 ADMIN_TOKEN，并尽快在服务器侧轮换该令牌。
    adminToken: 'CHANGE_ME_ADMIN_TOKEN',
    // 演示设备令牌（对应云端 SEED_DEMO=1 创建的 UNOQ-DEMO-001，用于未登录时的实时流）
    deviceToken: 'CHANGE_ME_DEVICE_TOKEN',
    accessToken: '',
    user: null,
  },
  onLaunch() {
    this.globalData.accessToken = wx.getStorageSync('accessToken') || ''
    this.globalData.user = wx.getStorageSync('user') || null
  },
})
