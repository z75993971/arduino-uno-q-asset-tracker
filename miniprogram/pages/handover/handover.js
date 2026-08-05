const api = require('../../utils/api.js')

Page({
  data: { id: '', handover_type: 'transport', from_party: '', to_party: '', signed_by: '', notes: '', submitting: false },
  onLoad(options) { this.setData({ id: options.id || '' }) },
  input(event) { this.setData({ [event.currentTarget.dataset.field]: event.detail.value }) },
  submit() {
    const data = this.data
    if (!data.id || !data.from_party.trim() || !data.to_party.trim()) {
      wx.showToast({ title: '请填写交接双方', icon: 'none' })
      return
    }
    this.setData({ submitting: true })
    api.createHandover(data.id, {
      handover_type: data.handover_type.trim(),
      from_party: data.from_party.trim(),
      to_party: data.to_party.trim(),
      signed_by: data.signed_by.trim(),
      notes: data.notes.trim(),
    }).then(() => {
      wx.showToast({ title: '交接已提交', icon: 'success' })
      setTimeout(() => wx.navigateBack(), 600)
    }).catch(() => {
      this.setData({ submitting: false })
      wx.showToast({ title: '提交失败', icon: 'none' })
    })
  },
})
