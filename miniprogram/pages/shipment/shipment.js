const api = require('../../utils/api.js')

Page({
  data: { id: '', shipment: null, events: [], loading: true },
  onLoad(options) {
    this.setData({ id: options.id || '' })
    this.load()
  },
  load() {
    if (!this.data.id) { this.setData({ loading: false }); return }
    api.request('/api/shipments/' + encodeURIComponent(this.data.id)).then(data => {
      this.setData({ shipment: data || null, events: data && data.events || [], loading: false })
    }).catch(() => {
      this.setData({ loading: false })
      wx.showToast({ title: '运单加载失败', icon: 'none' })
    })
  },
  goHandover() { wx.navigateTo({ url: '/pages/handover/handover?id=' + encodeURIComponent(this.data.id) }) },
  goCompliance() { wx.navigateTo({ url: '/pages/compliance/compliance?id=' + encodeURIComponent(this.data.id) }) },
})
