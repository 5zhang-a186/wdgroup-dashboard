<script setup lang="ts">
/**
 * 版块导入按钮：放在相关 PanelCard 标题右侧，点击即可把人工数据导入到“这个版块用的数据表”。
 *
 * 为什么放在卡片上而不是只做独立导入页：用户反馈“不知道导入之后哪里会变、根本找不到入口”，
 * 所以每个受人工数据影响的版块都在自己卡片上给出入口，并明确写出“导入哪个模板 → 会刷新哪些数据”。
 *
 * 按钮只负责入口和弹窗，模板定义/校验/入库都在后端 import_service（与导入页共用同一套），
 * 因此卡片导入、导入页导入、看板计算同源，不会出现两种口径。
 */
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '@/api'
import {
  KIND_LABEL,
  IMPORT_ROLES,
  IMPORT_EFFECTS,
  extractImportError,
  type ImportTemplate
} from '@/components/importHelpers'
import { useFilterStore } from '@/stores/filter'
import type { ImportPreview, ImportSubmitResult } from '@/types'

const props = defineProps<{
  templateCode: string   // 与后端 import_service.TEMPLATES 的 code 一致
  label?: string         // 按钮文字，默认“导入”
}>()

const store = useFilterStore()
const canImport = computed(() => IMPORT_ROLES.includes(store.role))
const effects = computed(() => IMPORT_EFFECTS[props.templateCode] || [])

const visible = ref(false)
const template = ref<ImportTemplate | null>(null)
const loading = ref(false)
const file = ref<File | null>(null)
const previewing = ref(false)
const submitting = ref(false)
const preview = ref<ImportPreview | null>(null)
const result = ref<ImportSubmitResult | null>(null)
const errorMsg = ref('')

/**
 * 预览表要展示的行：派生列（如“实收”）以系统算好的值覆盖文件里可能为空/可能填错的旧值，
 * 让用户在“校验预览”这一步直接看到“系统自动计算的结果”，而不是自己手填的原始值。
 * 后端 computed.columns 是 CSV 表头（中文列名），需映射回字段名再写进行数据。
 */
const previewRows = computed<Array<Record<string, any>>>(() => {
  const rows = preview.value?.preview ?? []
  const computedKeys = preview.value?.computed?.columns ?? []
  if (!computedKeys.length) return rows
  const fieldOf = (key: string) => template.value?.columns.find((c) => c.key === key)?.field || key
  const computedByRow = new Map<number, Record<string, any>>()
  for (const item of preview.value?.computed?.rows ?? []) {
    computedByRow.set(item.row_no, item)
  }
  return rows.map((row, idx) => {
    const merged = { ...row }
    for (const key of computedKeys) {
      const field = fieldOf(key)
      const computedRow = computedByRow.get(merged.row_no as number) ?? computedByRow.get(idx + 1)
      if (computedRow && computedRow[field] !== undefined) merged[field] = computedRow[field]
    }
    return merged
  })
})

/**
 * 打开弹窗时懒加载模板（列名/示例/说明都来自后端唯一来源）。
 * 无导入权限时按钮仍显示（入口可发现），但点击只提示如何切换角色，不打开弹窗。
 */
async function open() {
  if (!canImport.value) {
    ElMessage.warning('当前角色没有导入权限，请在右上角切换到「市场 / 财务 / 管理员」再试')
    return
  }
  visible.value = true
  errorMsg.value = ''
  preview.value = null
  result.value = null
  file.value = null
  loading.value = true
  try {
    const list = await api.importTemplates()
    template.value = list.find((t) => t.code === props.templateCode) || null
    if (!template.value) errorMsg.value = '未找到对应的导入模板'
  } catch (error: any) {
    errorMsg.value = extractImportError(error)
  } finally {
    loading.value = false
  }
}

function downloadTemplate(format: 'csv' | 'xlsx' = 'csv') {
  if (template.value) window.open(api.importTemplateUrl(template.value.code, format), '_blank')
}

/** 允许上传的文件后缀：Excel（.xlsx/.xlsm）与文本 CSV/TXT */
const ALLOWED_SUFFIX = /\.(csv|txt|xlsx|xlsm)$/i

function onFileChange(uploadFile: any) {
  const raw = uploadFile.raw as File | undefined
  if (!raw) return
  if (!ALLOWED_SUFFIX.test(raw.name)) {
    ElMessage.warning('请上传 Excel（.xlsx）或 CSV 文件')
    return
  }
  file.value = raw
  preview.value = null
  result.value = null
  errorMsg.value = ''
}

async function runPreview() {
  if (!template.value || !file.value) {
    ElMessage.warning('请先选择文件')
    return
  }
  previewing.value = true
  errorMsg.value = ''
  result.value = null
  try {
    preview.value = await api.importPreview(template.value.code, file.value)
  } catch (error: any) {
    errorMsg.value = extractImportError(error)
  } finally {
    previewing.value = false
  }
}

async function runSubmit() {
  if (!template.value || !file.value) return
  submitting.value = true
  errorMsg.value = ''
  try {
    result.value = await api.importSubmit(template.value.code, file.value)
    if (result.value.failed_rows > 0 && result.value.success_rows === 0) {
      ElMessage.warning('本次没有成功入库的行，请根据错误信息修正后重试')
    } else {
      ElMessage.success(
        `导入完成：成功 ${result.value.success_rows} 行，页面数据将自动刷新`
      )
      // 通知各视图：有数据变化，重新拉取当前页指标
      window.dispatchEvent(new CustomEvent('wd:data-imported'))
    }
    preview.value = null
  } catch (error: any) {
    errorMsg.value = extractImportError(error)
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <button
    class="section-import"
    :class="{ 'is-locked': !canImport }"
    type="button"
    :title="canImport ? '给这个版块导入人工数据' : '当前角色无导入权限，需切换到市场/财务/管理员'"
    @click="open"
  >
    <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
      <path
        d="M8 11V2m0 0L4.8 5.2M8 2l3.2 3.2M2 12.5h12"
        fill="none"
        stroke="currentColor"
        stroke-width="1.6"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
    <span>{{ label || '导入' }}</span>
  </button>

  <el-dialog
    v-model="visible"
    width="680px"
    :title="`导入数据 · ${template?.name || '…'}`"
    append-to-body
  >
    <div v-loading="loading">
      <template v-if="template">
        <div class="imp-desc">{{ template.description }}</div>
        <div class="imp-tip">
          先“校验预览”看到每行校验结果，确认无误再“确认导入”；导入成功后当前页数据会自动刷新。
        </div>
        <div v-if="effects.length" class="imp-effect">
          <div class="imp-effect-title">导入后将刷新这些数据：</div>
          <ul>
            <li v-for="(line, idx) in effects" :key="idx">{{ line }}</li>
          </ul>
        </div>

        <table class="imp-col-table">
          <thead>
            <tr>
              <th>列名（表头）</th>
              <th>是否必填</th>
              <th>类型</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="col in template.columns" :key="col.key">
              <td>
                <code>{{ col.key }}</code>
                <span v-if="col.derived" class="imp-derived-tag">系统计算</span>
                <div v-if="col.derived && col.formula" class="imp-formula">{{ col.formula }}</div>
              </td>
              <td>
                <template v-if="col.derived">不用填</template>
                <template v-else>{{ col.required ? '必填' : '选填' }}</template>
              </td>
              <td>{{ KIND_LABEL[col.kind] || col.kind }}</td>
            </tr>
          </tbody>
        </table>

        <div class="imp-actions">
          <el-button size="small" @click="downloadTemplate('xlsx')">下载模板 Excel</el-button>
          <el-button size="small" @click="downloadTemplate('csv')">下载模板 CSV</el-button>
          <el-upload
            :auto-upload="false"
            :show-file-list="false"
            accept=".xlsx,.xlsm,.csv,.txt"
            :on-change="onFileChange"
          >
            <el-button type="primary" size="small">选择文件</el-button>
          </el-upload>
          <span v-if="file" class="imp-file">{{ file.name }}</span>
          <el-button size="small" :disabled="!file" :loading="previewing" @click="runPreview">
            校验预览
          </el-button>
        </div>

        <div v-if="errorMsg" class="imp-msg imp-msg-err">{{ errorMsg }}</div>

        <template v-if="preview">
          <div class="imp-stats">
            <span>共 <b>{{ preview.total_rows }}</b> 行</span>
            <span class="ok">可导入 <b>{{ preview.valid_rows }}</b> 行</span>
            <span v-if="preview.error_rows" class="err">错误 <b>{{ preview.error_rows }}</b> 行</span>
          </div>
          <div v-if="preview.errors.length" class="imp-err-box">
            <div v-for="err in preview.errors" :key="`${err.row_no}-${err.message}`" class="imp-err-row">
              第 {{ err.row_no }} 行：{{ err.message }}
            </div>
          </div>
          <template v-if="preview.valid_rows > 0">
            <el-table :data="previewRows" size="small" max-height="200" class="imp-preview">
              <el-table-column
                v-for="col in template.columns"
                :key="col.field"
                :prop="col.field"
                :label="col.derived ? `${col.key}（系统计算）` : col.key"
                min-width="120"
              >
                <template #default="{ row }">
                  <span v-if="col.derived" class="imp-computed">{{ row[col.field] ?? '—' }}</span>
                  <template v-else>{{ row[col.field] ?? '' }}</template>
                </template>
              </el-table-column>
            </el-table>
            <div class="imp-submit">
              <el-button type="primary" :loading="submitting" @click="runSubmit">
                确认导入 {{ preview.valid_rows }} 行
              </el-button>
            </div>
          </template>
        </template>

        <div v-if="result" class="imp-result">
          <div class="imp-result-title">导入完成 · 批次号 {{ result.batch_no }}</div>
          <div>总 {{ result.total_rows }} 行 · 成功 {{ result.success_rows }} 行（新增 {{ result.insert_rows }} / 更新 {{ result.update_rows }}）· 失败 {{ result.failed_rows }} 行</div>
          <div class="imp-result-note">页面数据已按新数据自动刷新，可关闭弹窗查看变化。</div>
        </div>
      </template>
      <div v-else-if="errorMsg" class="imp-msg imp-msg-err">{{ errorMsg }}</div>
    </div>
  </el-dialog>
</template>

<style scoped>
.section-import {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 9px;
  font-size: 12px;
  color: #1a7f37;
  background: #fff;
  border: 1px solid #cbe9d0;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.15s;
}

.section-import:hover {
  color: #fff;
  background: #1a7f37;
  border-color: #1a7f37;
}

.section-import.is-locked {
  color: #9aa3b2;
  border-color: #e2e7ee;
}

.section-import.is-locked:hover {
  color: #6b7686;
  background: #f4f6f9;
  border-color: #d5dce6;
}

.imp-desc {
  font-size: 13px;
  color: var(--text, #1f2329);
  line-height: 1.6;
  margin-bottom: 6px;
}

.imp-tip {
  font-size: 12px;
  color: var(--muted, #8a94a6);
  line-height: 1.6;
  margin-bottom: 10px;
}

.imp-effect {
  padding: 8px 10px;
  background: #eef6ff;
  border: 1px solid #cfe2fb;
  border-radius: 6px;
  margin-bottom: 10px;
}

.imp-effect-title {
  font-size: 12px;
  font-weight: 600;
  color: #1f5fbf;
  margin-bottom: 4px;
}

.imp-effect ul {
  margin: 0;
  padding-left: 18px;
}

.imp-effect li {
  font-size: 12px;
  color: #33507f;
  line-height: 1.7;
}

.imp-col-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  margin-bottom: 12px;
}

.imp-col-table th,
.imp-col-table td {
  border: 1px solid var(--line, #e6ebf2);
  padding: 5px 8px;
  text-align: left;
}

.imp-col-table th {
  background: #f7f9fc;
  color: var(--muted-2, #6b7686);
  font-weight: 600;
}

.imp-col-table code {
  color: var(--accent, #2f6fed);
}

.imp-derived-tag {
  display: inline-block;
  margin-left: 4px;
  padding: 0 5px;
  font-size: 11px;
  line-height: 16px;
  color: #1f5fbf;
  background: #eef6ff;
  border: 1px solid #cfe2fb;
  border-radius: 3px;
}

.imp-formula {
  margin-top: 2px;
  font-size: 11px;
  color: #8a94a6;
}

.imp-computed {
  color: #1f5fbf;
  font-weight: 600;
}

.imp-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.imp-file {
  font-size: 12px;
  color: var(--text, #1f2329);
}

.imp-msg {
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 12px;
  margin-bottom: 10px;
}

.imp-msg-err {
  background: #fdf0ee;
  border: 1px solid #f6d3cd;
  color: #a3392b;
}

.imp-stats {
  display: flex;
  gap: 18px;
  font-size: 12.5px;
  color: var(--muted, #8a94a6);
  margin-bottom: 8px;
}

.imp-stats .ok b { color: #1a7f37; }
.imp-stats .err b { color: #b42318; }

.imp-err-box {
  padding: 8px 10px;
  background: #fdf0ee;
  border: 1px solid #f6d3cd;
  border-radius: 6px;
  max-height: 140px;
  overflow: auto;
  margin-bottom: 10px;
}

.imp-err-row {
  font-size: 12px;
  color: #a3392b;
  line-height: 1.7;
}

.imp-preview {
  margin-bottom: 10px;
}

.imp-submit {
  display: flex;
  justify-content: flex-end;
}

.imp-result {
  margin-top: 12px;
  padding: 10px 12px;
  background: #f2fbf4;
  border: 1px solid #cbe9d0;
  border-radius: 8px;
  font-size: 12.5px;
  color: var(--text, #1f2329);
  line-height: 1.7;
}

.imp-result-title {
  font-weight: 600;
  color: #1a7f37;
  margin-bottom: 4px;
}

.imp-result-note {
  color: var(--muted, #8a94a6);
}
</style>
