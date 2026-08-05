// 实时监控页：WebSocket 实时推送 + 初始 getLatest
// 云端 latest 响应为嵌套结构：
//   { device_id, ts(ms), location:{lat,lon,accuracy,source},
//     env:{temp,humidity,pressure}, imu:{ax,ay,az}, motion:{state,confidence} }
const api = require('../../utils/api.js')

// 设备端运动状态为中文，映射为展示文案与卡片配色 class
const MOTION = {
  '运动中': { txt: '运动中', cls: 'moving' },
  '静止': { txt: '静止', cls: 'static' },
  '震动': { txt: '震动', cls: 'vibration' },
  '倾斜': { txt: '倾斜', cls: 'tilt' },
}

function fmtTs(ts) {
  const t = new Date(ts)
  const p = n => (n < 10 ? '0' + n : '' + n)
  return p(t.getMonth() + 1) + '-' + p(t.getDate()) + ' ' + p(t.getHours()) + ':' + p(t.getMinutes()) + ':' + p(t.getSeconds())
}

Page({
  data: {
    id: '',
    name: '设备',
    online: false,
    motion: '-',
    motionRaw: '',
    temp: '-',
    hum: '-',
    pressure: '-',
    lat: '',
    lng: '',
    acc: '-',
    updatedAt: '-',
    showMap: false,
    battery: '-',
    voltage: '-',
    charging: '状态未知',
    runtime: '-',
    shipment: null,
    shipmentNo: '暂无活动运单',
    shipmentStatus: '-',
    temperatureRange: '--',
  },

  onLoad(q) {
    this.setData({ id: q.id || '' })
    this._loadOnce()
    this._loadShipment()
    this._connect()
  },

  onUnload() {
    if (this._sock) this._sock.close()
  },

  _loadOnce() {
    const id = this.data.id
    if (!id) return
    api.getLatest(id).then(d => this._apply(d)).catch(() => {})
  },

  _loadShipment() {
    api.getDeviceShipment(this.data.id).then(shipment => {
      const profile = shipment && shipment.temperature_profile_snapshot || {}
      this.setData({
        shipment: shipment || null,
        shipmentNo: shipment ? shipment.shipment_no || shipment.id : '暂无活动运单',
        shipmentStatus: shipment ? shipment.status : '-',
        temperatureRange: profile.min_temp == null || profile.max_temp == null ? '--' : profile.min_temp + ' ~ ' + profile.max_temp + '°C',
      })
    }).catch(() => {})
  },

  _connect() {
    const id = this.data.id
    if (!id) return
    const sock = api.connectStream(id)
    this._sock = sock
    sock.onMessage(res => {
      try {
        const d = JSON.parse(res.data)
        if (d.type && d.type !== 'telemetry') return
        this._apply(d.payload || d)
      } catch (e) {}
    })
    sock.onOpen(() => this.setData({ online: true }))
    sock.onClose(() => this.setData({ online: false }))
    sock.onError(() => this.setData({ online: false }))
  },

  _apply(d) {
    const loc = d.location || {}
    const env = d.env || {}
    const power = d.power || {}
    const m = d.motion || {}
    const st = m.state || '-'
    const info = MOTION[st] || { txt: st, cls: '' }
    this.setData({
      name: d.device_id || this.data.name,
      motion: info.txt,
      motionRaw: info.cls,
      temp: env.temp != null ? env.temp.toFixed(1) : '-',
      hum: env.humidity != null ? env.humidity.toFixed(1) : '-',
      pressure: env.pressure != null ? env.pressure.toFixed(0) : '-',
      lat: loc.lat != null ? loc.lat.toFixed(5) : '',
      lng: loc.lon != null ? loc.lon.toFixed(5) : '',
      acc: loc.accuracy != null ? loc.accuracy.toFixed(0) : '-',
      battery: power.battery_pct != null ? power.battery_pct.toFixed(0) : '-',
      voltage: power.battery_voltage != null ? power.battery_voltage.toFixed(2) : '-',
      charging: power.charging == null ? '状态未知' : (power.charging ? '充电中' : '未充电'),
      runtime: power.estimated_runtime_hours != null ? power.estimated_runtime_hours.toFixed(1) : '-',
      updatedAt: d.ts ? fmtTs(d.ts) : fmtTs(Date.now()),
      showMap: loc.lat != null && loc.lon != null,
    })
  },

  goTrack() {
    wx.navigateTo({ url: '/pages/track/track?id=' + this.data.id })
  },

  goAlerts() {
    wx.navigateTo({ url: '/pages/alerts/alerts?device_id=' + encodeURIComponent(this.data.id) })
  },

  goShipment() {
    if (!this.data.shipment) return
    wx.navigateTo({ url: '/pages/shipment/shipment?id=' + encodeURIComponent(this.data.shipment.id) })
  },
})
