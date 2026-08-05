const api = require('../../utils/api.js')

Page({
  data: { devices: [], loading: true },
  onShow() { this.load() },
  onPullDownRefresh() { this.load(() => wx.stopPullDownRefresh()) },
  load(done) {
    this.setData({ loading: true })
    api.getDevices().then(devices => {
      this.setData({ devices: devices || [], loading: false })
      if (done) done()
    }).catch(() => {
      this.setData({ loading: false })
      wx.showToast({ title: '设备加载失败', icon: 'none' })
      if (done) done()
    })
  },
  open(event) {
    wx.navigateTo({ url: '/pages/live/live?id=' + encodeURIComponent(event.currentTarget.dataset.id) })
  },
  openProfile() { wx.navigateTo({ url: '/pages/profile/profile' }) },
  openNotifications() { wx.navigateTo({ url: '/pages/profile/profile?tab=notifications' }) },
})
