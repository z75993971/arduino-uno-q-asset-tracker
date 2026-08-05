// 告警记录页：调用 /api/alerts -> [{ id, device_id, type, severity, message, value, ts(ms), ack }]
const api = require('../../utils/api.js')

const LEVEL_TXT = { info: '提示', warning: '警告', critical: '严重' }

function fmtTs(ts) {
  const t = new Date(ts)
  const p = n => (n < 10 ? '0' + n : '' + n)
  return p(t.getMonth() + 1) + '-' + p(t.getDate()) + ' ' + p(t.getHours()) + ':' + p(t.getMinutes()) + ':' + p(t.getSeconds())
}

Page({
  data: { list: [], deviceId: '', loading: true },

  onLoad(q) {
    this.setData({ deviceId: q.device_id || '' })
    this.load()
  },

  onPullDownRefresh() {
    this.load(() => wx.stopPullDownRefresh())
  },

  load(done) {
    this.setData({ loading: true })
    api.getAlerts(this.data.deviceId).then(d => {
      const list = (d || []).map(a => ({
        id: a.id,
        level: a.severity,
        levelTxt: LEVEL_TXT[a.severity] || a.severity,
        type: a.type,
        msg: a.message,
        time: a.ts ? fmtTs(a.ts) : '',
        active: !!a.active,
        statusTxt: a.active ? '活动' : '已恢复',
        ack: !!a.ack,
        occurrences: a.occurrences || 1,
        resolvedTime: a.resolved_ts ? fmtTs(a.resolved_ts) : '',
      }))
      this.setData({ list, loading: false })
      if (done) done()
    }).catch(() => {
      this.setData({ loading: false })
      wx.showToast({ title: '加载失败', icon: 'none' })
      if (done) done()
    })
  },

  ack(event) {
    const id = event.currentTarget.dataset.id
    api.ackAlert(id).then(() => {
      this.setData({ list: this.data.list.map(item => item.id === id ? Object.assign({}, item, { ack: true }) : item) })
      wx.showToast({ title: '已确认' })
    }).catch(() => wx.showToast({ title: '确认失败', icon: 'none' }))
  },
})
