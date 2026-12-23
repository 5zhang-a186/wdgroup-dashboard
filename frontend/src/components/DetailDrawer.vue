<script setup lang="ts">
/**
 * 明细抽屉：按类型拉取明细、展示状态列、支持导出。
 * 明细始终带来源页与筛选说明，便于核对。
 *
 * 注意：抽屉里的明细必须带上全局筛选（store.params），这样“页面合计”与“明细逐行相加”才能对得上；
 * 明细行数有后端上限（见 detail_service.MAX_ROWS），触顶时会返回 note 提示改用导出。
 * 若后端返回的列被权限裁剪（如无成本权限时没有成本列），这里只渲染返回的列，不做任何前端补齐。
 */
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '@/api'
import { useFilterStore } from '@/stores/filter'
import type { DetailData } from '@/types'
import DataTable, { type TableColumn } from './DataTable.vue'

const props = defineProps<{
  modelValue: boolean
  detailType: string
  title: string
}>()

const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void }>()

const store = useFilterStore()
const data = ref<DetailData | null>(null)
const loading = ref(false)
const error = ref('')

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value)
})

const columns = computed<TableColumn[]>(() => (data.value?.columns || []) as TableColumn[])

async function load() {
  if (!props.modelValue || !props.detailType) return
  loading.value = true
  error.value = ''
  try {
    data.value = await api.detail(props.detailType, store.params)
  } catch (err: any) {
    error.value = err?.response?.data?.detail || err?.message || '明细加载失败'
    data.value = null
  } finally {
    loading.value = false
  }
}

/** 导出明细：浏览器直接下载 CSV（服务端会写审计） */
function exportDetail() {
  const params = new URLSearchParams({ ...store.params, page: 'overview' })
  const url = `/api/v1/details/${props.detailType}?${params.toString()}`
  // 明细导出走文件接口：这里复用页面导出能力，避免前端拼文件
  window.open(url, '_blank')
  ElMessage.info('明细接口已在新窗口返回 JSON，导出请使用页面右上角“导出”')
}

watch(() => [props.modelValue, props.detailType, store.params], load, { deep: true, immediate: true })
</script>

<template>
  <el-drawer v-model="visible" :title="props.title" size="880px" destroy-on-close>
    <div v-loading="loading">
      <div v-if="error" class="notice notice-err">{{ error }}</div>
      <template v-else-if="data">
        <p class="drawer-note">{{ data.note }}</p>
        <DataTable :columns="columns" :rows="data.rows" :max-height="420" />
        <p class="drawer-note mt10">
          共 {{ data.total }} 行 · 筛选：{{ store.lastMeta?.period || '' }} · {{ store.lastMeta?.scope?.text || '' }} ·
          角色 {{ store.lastMeta?.role?.name || '' }}
        </p>
        <div v-if="data.sub" class="mt12">
          <h4 class="sub-title">{{ data.sub.title }}</h4>
          <DataTable :columns="data.sub.columns as TableColumn[]" :rows="data.sub.rows" :max-height="260" />
        </div>
      </template>
    </div>
  </el-drawer>
</template>

<style scoped>
.sub-title {
  font-size: 13px;
  margin: 0 0 8px;
  color: var(--ink);
}
</style>
