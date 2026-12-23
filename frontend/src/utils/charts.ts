/**
 * 图表配置构造器：把后端数据转成 ECharts option，避免各页面重复写样式。
 *
 * 展示约定（改动前请保持一致，否则同一数字在不同图表里显示不同）：
 * - 比率类数据后端传小数（0.1234），这里统一乘 100 显示为 1 位小数的百分数；
 * - 金额类 tooltip 显示整元 + “元”，坐标轴超过 1 万折算为“万”；
 * - 空值（null）一律显示为“—”，不显示 0，与“缺失不补 0”的口径一致。
 * 这些函数只做格式化与组装，不做任何业务计算。
 */

const AXIS_COLOR = '#98a1b0'
const GRID_COLOR = '#eef1f5'

const baseGrid = { left: 58, right: 18, top: 22, bottom: 30 }

/** 折线图：支持多条序列与百分比刻度。 */
export function lineOption(config: {
  labels: string[]
  series: Array<{ name: string; data: Array<number | null>; color: string; area?: boolean }>
  percent?: boolean
  money?: boolean
}) {
  return {
    grid: baseGrid,
    tooltip: {
      trigger: 'axis',
      valueFormatter: (value: number) => {
        if (value === null || value === undefined) return '—'
        if (config.percent) return `${(value * 100).toFixed(1)}%`
        if (config.money) return `${Math.round(value).toLocaleString('zh-CN')} 元`
        return `${Math.round(value).toLocaleString('zh-CN')}`
      }
    },
    legend: { show: config.series.length > 1, right: 0, top: 0, itemWidth: 10, itemHeight: 10 },
    xAxis: {
      type: 'category',
      data: config.labels,
      axisLine: { lineStyle: { color: GRID_COLOR } },
      axisTick: { show: false },
      axisLabel: { color: AXIS_COLOR, fontSize: 10 }
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: GRID_COLOR } },
      axisLabel: {
        color: AXIS_COLOR,
        fontSize: 10,
        formatter: (value: number) => {
          if (config.percent) return `${(value * 100).toFixed(0)}%`
          if (Math.abs(value) >= 10000) return `${(value / 10000).toFixed(0)}万`
          return `${value}`
        }
      }
    },
    series: config.series.map((item) => ({
      name: item.name,
      type: 'line',
      smooth: true,
      symbol: 'none',
      data: item.data,
      lineStyle: { width: 2, color: item.color },
      itemStyle: { color: item.color },
      areaStyle: item.area ? { color: item.color, opacity: 0.08 } : undefined
    }))
  }
}

/** 柱状图：支持堆叠。 */
export function barOption(config: {
  labels: string[]
  series: Array<{ name: string; data: number[]; color: string }>
  stacked?: boolean
  money?: boolean
  percent?: boolean
}) {
  return {
    grid: baseGrid,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      valueFormatter: (value: number) => {
        if (config.percent) return `${(value * 100).toFixed(1)}%`
        if (config.money) return `${Math.round(value).toLocaleString('zh-CN')} 元`
        return `${Math.round(value).toLocaleString('zh-CN')}`
      }
    },
    legend: { show: config.series.length > 1, right: 0, top: 0, itemWidth: 10, itemHeight: 10 },
    xAxis: {
      type: 'category',
      data: config.labels,
      axisLine: { lineStyle: { color: GRID_COLOR } },
      axisTick: { show: false },
      axisLabel: { color: AXIS_COLOR, fontSize: 11 }
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: GRID_COLOR } },
      axisLabel: {
        color: AXIS_COLOR,
        fontSize: 10,
        formatter: (value: number) => {
          if (config.percent) return `${(value * 100).toFixed(0)}%`
          if (Math.abs(value) >= 10000) return `${(value / 10000).toFixed(0)}万`
          return `${value}`
        }
      }
    },
    series: config.series.map((item) => ({
      name: item.name,
      type: 'bar',
      stack: config.stacked ? 'total' : undefined,
      barMaxWidth: config.stacked ? 42 : 30,
      data: item.data,
      itemStyle: { color: item.color, borderRadius: config.stacked ? 0 : [2, 2, 0, 0] }
    }))
  }
}

/** 横向条形图：用于差评主题等排行。 */
export function hBarOption(config: {
  labels: string[]
  values: number[]
  color?: string
}) {
  return {
    grid: { left: 76, right: 40, top: 8, bottom: 8 },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    xAxis: { type: 'value', show: false },
    yAxis: {
      type: 'category',
      data: config.labels,
      inverse: true,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#374151', fontSize: 11 }
    },
    series: [
      {
        type: 'bar',
        data: config.values,
        barMaxWidth: 14,
        itemStyle: { color: config.color || '#c0392b', borderRadius: [0, 3, 3, 0] },
        label: { show: true, position: 'right', color: '#6b7280', fontSize: 10 }
      }
    ]
  }
}
