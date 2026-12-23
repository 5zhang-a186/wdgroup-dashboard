<script setup lang="ts">
/**
 * 通用表格：按列配置渲染，内置金额/比率/状态/同环比格式化。
 * 点击行可触发 row-click（用于下钻到门店）。
 *
 * 列类型约定：
 * - money/percent/int/number：右对齐等宽数字（tabular-nums），金额与比率都由 format.ts 统一格式化；
 * - delta：同环比，由 fmtDelta 输出文本与涨跌配色（正红负绿中文习惯在这里由 .up/.down 控制）；
 * - status：用 StatusTag 渲染五类数据状态，不在表格里直接显示英文枚举值。
 * 表格本身不排序、不筛选，排名与排序一律由后端返回顺序决定，避免前后端排序口径不一致。
 */
import StatusTag from './StatusTag.vue'
import { fmtCell, fmtDelta } from '@/utils/format'

export interface TableColumn {
  key: string
  label: string
  type?: 'money' | 'percent' | 'int' | 'number' | 'delta' | 'status' | 'text'
  align?: 'left' | 'right' | 'center'
  width?: number
  minWidth?: number
}

const props = defineProps<{
  columns: TableColumn[]
  rows: Array<Record<string, any>>
  height?: number
  maxHeight?: number
  clickable?: boolean
  emptyText?: string
}>()

const emit = defineEmits<{ (e: 'row-click', row: Record<string, any>): void }>()

function cellText(row: Record<string, any>, column: TableColumn) {
  if (column.type === 'delta') return fmtDelta(row[column.key])
  return fmtCell(row[column.key], column.type)
}

function cellClass(column: TableColumn) {
  return column.type === 'money' || column.type === 'percent' || column.type === 'int' || column.type === 'number'
    ? 'num-right'
    : ''
}

function onRowClick(row: Record<string, any>) {
  if (props.clickable) emit('row-click', row)
}
</script>

<template>
  <el-table
    :data="props.rows"
    size="small"
    :height="props.height"
    :max-height="props.maxHeight"
    :empty-text="props.emptyText || '当前筛选范围无数据'"
    :row-style="props.clickable ? { cursor: 'pointer' } : undefined"
    @row-click="onRowClick"
  >
    <el-table-column
      v-for="column in props.columns"
      :key="column.key"
      :prop="column.key"
      :label="column.label"
      :width="column.width"
      :min-width="column.minWidth"
      :align="column.align || 'left'"
      :class-name="cellClass(column)"
    >
      <template #default="{ row }">
        <StatusTag v-if="column.type === 'status'" :status="String(row[column.key] ?? '')" />
        <span v-else-if="column.type === 'delta'" :class="fmtDelta(row[column.key]).cls">
          {{ fmtDelta(row[column.key]).text }}
        </span>
        <span v-else>{{ cellText(row, column) }}</span>
      </template>
    </el-table-column>
  </el-table>
</template>

<style scoped>
:deep(.num-right) {
  font-variant-numeric: tabular-nums;
  font-weight: 550;
  color: #111827;
}
</style>
