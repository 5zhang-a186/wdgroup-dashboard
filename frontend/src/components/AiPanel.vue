<script setup lang="ts">
/**
 * AI 面板：预设问题、自由提问、生成月报。
 * 回答中的数字全部来自后端聚合结果；面板只负责展示与追溯信息。
 */
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '@/api'
import { useFilterStore } from '@/stores/filter'
import type { AiResult } from '@/types'
import DataTable, { type TableColumn } from './DataTable.vue'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void }>()

const store = useFilterStore()
const question = ref('')
const loading = ref(false)
const messages = ref<Array<{ question: string; result?: AiResult; report?: string; error?: string }>>([])

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value)
})

const presets = [
  '上月哪些店实收下滑，客流和人均各变了多少？',
  '本期外卖各平台表现如何？',
  '毛利率和扣费后贡献率是多少？',
  '本期差评主要集中在哪些主题？',
  '预算完成率和缺口情况',
  '本月实收比上上月',
  '本月和上月对比',
  '上月实收环比'
]

async function ask(text?: string) {
  const query = (text ?? question.value).trim()
  if (!query || loading.value) return
  question.value = ''
  loading.value = true
  const item: { question: string; result?: AiResult; error?: string } = { question: query }
  messages.value.push(item)
  try {
    item.result = await api.ask(query, store.params)
  } catch (err: any) {
    item.error = err?.response?.data?.detail || err?.message || '问数失败'
  } finally {
    loading.value = false
  }
}

async function buildReport() {
  if (loading.value) return
  loading.value = true
  const item: { question: string; report?: string; error?: string } = { question: '生成运营月报' }
  messages.value.push(item)
  try {
    const result = await api.report(store.params)
    item.report = result.markdown
  } catch (err: any) {
    item.error = err?.response?.data?.detail || err?.message || '月报生成失败'
  } finally {
    loading.value = false
  }
}

/** 下载月报 Markdown */
function downloadReport(markdown?: string) {
  if (!markdown) return
  const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `WD运营月报_${store.lastMeta?.period || ''}.md`
  link.click()
  URL.revokeObjectURL(url)
  ElMessage.success('月报已下载')
}

function tableColumns(result?: AiResult): TableColumn[] {
  return (result?.table?.columns || []) as TableColumn[]
}
</script>

<template>
  <el-drawer v-model="visible" title="AI 问数" size="520px" destroy-on-close>
    <div class="ai-presets">
      <el-button v-for="item in presets" :key="item" size="small" round @click="ask(item)">
        {{ item }}
      </el-button>
      <el-button size="small" type="primary" plain @click="buildReport">生成月报</el-button>
    </div>

    <div v-if="!messages.length" class="notice notice-info">
      仅支持口径白名单内的指标（实收、客流、人均、折扣率、新增会员、外卖占比、预算完成率、毛利率、扣费后贡献率等）。
      回答中的数字均来自当前筛选范围的聚合结果，并附带口径与追溯信息。
    </div>

    <div v-for="(message, index) in messages" :key="index" class="ai-item">
      <div class="ai-question">{{ message.question }}</div>

      <div v-if="message.error" class="notice notice-err">{{ message.error }}</div>

      <template v-else-if="message.result">
        <div class="ai-answer">
          <p>{{ message.result.summary }}</p>
          <DataTable
            v-if="message.result.table"
            :columns="tableColumns(message.result)"
            :rows="message.result.table.rows"
            :max-height="260"
          />
          <ul v-if="message.result.bullets?.length" class="ai-bullets">
            <li v-for="bullet in message.result.bullets" :key="bullet">{{ bullet }}</li>
          </ul>
          <div class="ai-reference">追溯：{{ message.result.reference }}</div>
        </div>
      </template>

      <template v-else-if="message.report">
        <div class="ai-answer">
          <pre class="report">{{ message.report }}</pre>
          <el-button size="small" type="primary" plain @click="downloadReport(message.report)">
            下载月报（.md）
          </el-button>
        </div>
      </template>

      <div v-else class="ai-answer muted">正在按当前筛选范围计算…</div>
    </div>

    <template #footer>
      <div class="ai-footer">
        <el-input
          v-model="question"
          placeholder="例如：上月哪些店实收下滑，客流和人均各变了多少？"
          @keyup.enter="ask()"
        />
        <el-button type="primary" :loading="loading" @click="ask()">提问</el-button>
      </div>
    </template>
  </el-drawer>
</template>

<style scoped>
.ai-footer {
  display: flex;
  gap: 8px;
}

.report {
  white-space: pre-wrap;
  font-size: 11.5px;
  line-height: 1.7;
  background: #fafbfd;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px;
  max-height: 320px;
  overflow: auto;
  margin: 0 0 10px;
}

.muted {
  color: var(--muted-2);
}
</style>
