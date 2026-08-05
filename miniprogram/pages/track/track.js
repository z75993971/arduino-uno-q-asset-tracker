// 轨迹回放页：调用 /api/devices/:id/track -> { device_id, points:[{ts,lat,lon}] }
const api = require('../../utils/api.js')

Page({
  data: {
    id: '',
    points: [],
    markers: [],
    polyline: [],
    center: { latitude: 39.9042, longitude: 116.4074 },
    scale: 12,
    count: 0,
    hours: 24,
  },

  onLoad(q) {
    this.setData({ id: q.id || '' })
    this.load()
  },

  load() {
    const id = this.data.id
    if (!id) return
    api.getTrack(id, this.data.hours).then(res => {
      const raw = res.points || []
      const pts = raw.filter(p => p.lat != null && p.lon != null)
      if (pts.length === 0) {
        this.setData({ count: 0 })
        wx.showToast({ title: '该时段无轨迹', icon: 'none' })
        return
      }
      const poly = pts.map(p => ({ latitude: p.lat, longitude: p.lon }))
      const first = poly[0]
      const last = poly[poly.length - 1]
      this.setData({
        points: pts,
        polyline: [{ points: poly, color: '#38bdf8', width: 5, arrowLine: true }],
        markers: [
          { id: 1, latitude: first.latitude, longitude: first.longitude, width: 24, height: 24, anchor: { x: 0.5, y: 1 }, callout: { content: '起点', color: '#fff', bgColor: '#10b981', padding: 6, display: 'BYCLICK' } },
          { id: 2, latitude: last.latitude, longitude: last.longitude, width: 24, height: 24, anchor: { x: 0.5, y: 1 }, callout: { content: '终点', color: '#fff', bgColor: '#ef4444', padding: 6, display: 'BYCLICK' } },
        ],
        center: first,
        count: pts.length,
      })
    }).catch(() => wx.showToast({ title: '加载失败', icon: 'none' }))
  },

  range(e) {
    this.setData({ hours: Number(e.currentTarget.dataset.h) }, () => this.load())
  },
})
