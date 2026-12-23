<script setup lang="ts">
/**
 * 通用图表容器：封装 ECharts 的初始化、重绘与自适应。
 * 只接收 option，不掺业务逻辑，页面负责组装 option。
 *
 * 实现要点：
 * - setOption(option, true) 使用 notMerge，整套替换而不是合并：筛选切换后序列数量可能变少，
 *   合并模式会残留上一次的旧序列；
 * - 组件卸载时 dispose 并置空引用，防止路由切换后实例泄漏；
 * - empty 为真时渲染“无数据”占位而不初始化实例，避免空数据时画出空白坐标系。
 * 自适应只监听 window resize，若容器自身尺寸随布局变化（如侧栏折叠），需要父组件手动触发 resize。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'

const props = defineProps<{
  option: Record<string, any>
  height?: number
  empty?: boolean
}>()

const el = ref<HTMLDivElement | null>(null)
let chart: echarts.ECharts | null = null

function render() {
  if (!el.value) return
  if (!chart) chart = echarts.init(el.value)
  chart.setOption(props.option, true)
}

function resize() {
  chart?.resize()
}

onMounted(() => {
  render()
  window.addEventListener('resize', resize)
})

watch(
  () => props.option,
  () => render(),
  { deep: true }
)

onBeforeUnmount(() => {
  window.removeEventListener('resize', resize)
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div v-if="props.empty" class="empty">当前筛选范围无数据</div>
  <div v-else ref="el" class="chart" :style="{ height: `${props.height || 240}px` }"></div>
</template>
