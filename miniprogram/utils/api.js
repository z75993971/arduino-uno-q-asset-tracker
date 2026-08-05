// 云端 API 客户端
const app = getApp()

function encode(value) {
  return encodeURIComponent(value == null ? '' : String(value))
}

function accessToken() {
  const global = app.globalData
  return global.accessToken || global.adminToken || ''
}

function header(useAdmin) {
  const global = app.globalData
  const token = useAdmin === false ? global.deviceToken : accessToken()
  return { Authorization: 'Bearer ' + token }
}

function request(path, options = {}) {
  const global = app.globalData
  return new Promise((resolve, reject) => {
    wx.request({
      url: global.baseUrl + path,
      method: options.method || 'GET',
      data: options.data,
      header: Object.assign({ 'Content-Type': 'application/json' }, header(options.admin !== false)),
      success: response => {
        if (response.statusCode >= 200 && response.statusCode < 300) resolve(response.data)
        else reject(response)
      },
      fail: reject,
    })
  })
}

module.exports = {
  request,
  login: (username, password) => request('/api/auth/login', { method: 'POST', data: { username, password } }),
  getMe: () => request('/api/auth/me'),
  getDevices: () => request('/api/devices'),
  getLatest: id => request('/api/devices/' + encode(id) + '/latest'),
  getHistory: (id, hours) => request('/api/devices/' + encode(id) + '/history?hours=' + encode(hours || 24)),
  getTrack: (id, hours) => request('/api/devices/' + encode(id) + '/track?hours=' + encode(hours || 24)),
  getAlerts: deviceId => request('/api/alerts' + (deviceId ? '?device_id=' + encode(deviceId) : '')),
  ackAlert: id => request('/api/alerts/' + encode(id) + '/ack', { method: 'POST' }),
  getDeviceShipment: id => request('/api/devices/' + encode(id) + '/shipment'),
  getCompliance: shipmentId => request('/api/shipments/' + encode(shipmentId) + '/compliance/summary'),
  getHandovers: shipmentId => request('/api/shipments/' + encode(shipmentId) + '/handovers'),
  createHandover: (shipmentId, data) => request('/api/shipments/' + encode(shipmentId) + '/handovers', { method: 'POST', data }),
  getNotifications: () => request('/api/notifications'),
  readNotification: id => request('/api/notifications/' + encode(id) + '/read', { method: 'POST' }),
  reportUrl: shipmentId => app.globalData.baseUrl + '/api/shipments/' + encode(shipmentId) + '/compliance/report',
  connectStream: id => {
    const global = app.globalData
    return wx.connectSocket({
      url: global.baseUrl.replace(/^http/, 'ws') + '/api/devices/' + encode(id) + '/stream?token=' + encode(accessToken() || global.deviceToken),
    })
  },
}
