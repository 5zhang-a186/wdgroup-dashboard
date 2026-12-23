/**
 * 统一格式化工具：保证全站数字呈现一致。
 *
 * 关键约定：后端所有比率都以小数下发（0.1234 = 12.34%），格式化时统一乘 100；
 * 所有函数对 null/undefined/NaN 一律返回“—”，绝不能显示成 0 或 0.0%，
 * 因为缺失数据与“真实为 0”在业务上是两种结论。
 * fmtDelta 的 cls 以 ±0.05% 为阈值算作“持平”，避免四舍五入后显示 0.0% 却标红/标绿。
 */

/** 金额：≥1 万显示“万”，≥1 亿显示“亿”，否则千分位。 */
export function fmtMoney(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  const abs = Math.abs(value)
  if (abs >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`
  if (abs >= 1e4) return `${(value / 1e4).toFixed(1)} 万`
  return Math.round(value).toLocaleString('zh-CN')
}

/** 金额（精确到元，用于表格）。 */
export function fmtYuan(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return Math.round(value).toLocaleString('zh-CN')
}

/** 计数：千分位。 */
export function fmtInt(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return Math.round(value).toLocaleString('zh-CN')
}

/** 比率：小数转百分数，保留 1 位。 */
export function fmtPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return `${(value * 100).toFixed(digits)}%`
}

/** 普通数字，保留指定小数位。 */
export function fmtNumber(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return value.toFixed(digits)
}

/** KPI 主值：按单位决定展示形态，返回文本与单位。 */
export function fmtKpi(value: number | null | undefined, unit: string): { text: string; unit: string } {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return { text: unit === '%' ? '—' : '—', unit: unit === '%' ? '' : unit }
  }
  if (unit === '%') return { text: (value * 100).toFixed(1), unit: '%' }
  if (unit === '元') return { text: fmtMoney(value), unit: '元' }
  if (unit === '元/单' || unit === '元/人') return { text: fmtNumber(value, 1), unit: unit }
  if (unit === '分') return { text: fmtNumber(value, 2), unit: '分' }
  return { text: fmtInt(value), unit }
}

/** 同比/环比：isPp 为真时按百分点展示。 */
export function fmtDelta(value: number | null | undefined, isPp = false): { text: string; cls: string } {
  if (value === null || value === undefined || Number.isNaN(value)) return { text: '—', cls: 'flat' }
  const cls = value > 0.0005 ? 'up' : value < -0.0005 ? 'down' : 'flat'
  const sign = value > 0 ? '+' : ''
  const text = isPp ? `${sign}${(value * 100).toFixed(1)}pp` : `${sign}${(value * 100).toFixed(1)}%`
  return { text, cls }
}

/**
 * 状态标签：后端返回中文状态或语义标记，统一映射配色。
 *
 * 先按中文关键字匹配（后端部分字段直接下发中文状态），再按语义标记匹配；
 * 未识别的状态落到 status-ok 而不是报错，保证新状态上线时页面不会出现无名样式块。
 * 五类状态（正常/不适用/待补/缺失/无权限）的配色语义需与需求文档的“数据状态”说明保持一致。
 */
export function statusClass(status: string): string {
  const text = status || ''
  if (text.includes('不适用')) return 'status-na'
  if (text.includes('待补') || text.includes('待财务确认')) return 'status-pending'
  if (text.includes('缺失') || text.includes('异常')) return 'status-missing'
  if (text.includes('拆分不一致')) return 'status-mismatch'
  if (text.includes('闭店')) return 'status-closed'
  if (text.includes('无权限') || text === 'restricted') return 'status-restricted'
  if (text === 'not_applicable') return 'status-na'
  if (text === 'pending_finance') return 'status-finance'
  if (text === '正常' || text === 'ok') return 'status-ok'
  return 'status-ok'
}

/** 状态标签文案（把内部标记转成可读中文）。 */
export function statusText(status: string): string {
  const map: Record<string, string> = {
    not_applicable: '不适用',
    pending_finance: '待财务确认',
    restricted: '无权限',
    ok: '正常'
  }
  return map[status] || status || '—'
}

/** 明细单元格格式化。 */
export function fmtCell(value: any, type?: string): string {
  if (value === null || value === undefined || value === '') return '—'
  if (type === 'percent') return fmtPercent(value)
  if (type === 'money') return fmtYuan(value)
  if (type === 'int') return fmtInt(value)
  if (type === 'number') return fmtNumber(Number(value), 1)
  return String(value)
}
