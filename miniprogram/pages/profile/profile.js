const api = require('../../utils/api.js')
const app = getApp()

Page({
  data: { username: 'admin', password: '', user: null, notifications: [], loading: false, showNotifications: false },
  onLoad(options) {
    this.setData({ user: app.globalData.user, showNotifications: options.tab === 'notifications' })
    if (app.globalData.accessToken) this.loadNotifications()
  },
  input(event) { this.setData({ [event.currentTarget.dataset.field]: event.detail.value }) },
  login() {
    this.setData({ loading: true })
    api.login(this.data.username, this.data.password).then(result => {
      const token = result.api_token || result.access_token || result.token || ''
      const user = result.user || null
      app.globalData.accessToken = token
      app.globalData.user = user
      wx.setStorageSync('accessToken', token)
      wx.setStorageSync('user', user)
      this.setData({ user, loading: false })
      wx.showToast({ title: '登录成功' })
      this.loadNotifications()
    }).catch(() => {
      this.setData({ loading: false })
      wx.showToast({ title: '登录失败', icon: 'none' })
    })
  },
  loadNotifications() {
    api.getNotifications().then(list => this.setData({ notifications: list || [] })).catch(() => {
      wx.showToast({ title: '通知加载失败', icon: 'none' })
    })
  },
  readNotification(event) {
    const id = event.currentTarget.dataset.id
    api.readNotification(id).then(() => {
      this.setData({ notifications: this.data.notifications.map(item => item.id === id ? Object.assign({}, item, { read: true }) : item) })
    }).catch(() => wx.showToast({ title: '操作失败', icon: 'none' }))
  },
})
