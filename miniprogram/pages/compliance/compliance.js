const api = require('../../utils/api.js')

const STATE = { compliant: '合规', non_compliant: '不合规', no_data: '无数据' }
function value(v, suffix) { return v == null ? '--' : v + (suffix || '') }

Page({
  data: { id: '', summary: null, loading: true, stateText: '', range: '--', min: '--', max: '--', avg: '--', coverage: '--', count: '--', excursions: '--', minutes: '--' },
  onLoad(options) { this.setData({ id: options.id || '' }); this.load() },
  load() {
    if (!this.data.id) { this.setData({ loading: false }); return }
    api.getCompliance(this.data.id).then(summary => {
      const profile = summary.temperature_profile || {}
      this.setData({
        summary,
        loading: false,
        stateText: STATE[summary.state] || summary.state,
        range: profile.min_temp == null || profile.max_temp == null ? '--' : profile.min_temp + ' ~ ' + profile.max_temp + '°C',
        min: value(summary.min, '°C'), max: value(summary.max, '°C'), avg: value(summary.avg, '°C'),
        coverage: value(summary.sampling_coverage_pct, '%'), count: value(summary.sample_count),
        excursions: value(summary.excursion_count), minutes: value(summary.total_excursion_minutes, ' 分钟'),
      })
    }).catch(() => {
      this.setData({ loading: false })
      wx.showToast({ title: '合规数据加载失败', icon: 'none' })
    })
  },
  copyReport() {
    wx.setClipboardData({ data: api.reportUrl(this.data.id), success: () => wx.showToast({ title: '报告地址已复制' }) })
  },
})
