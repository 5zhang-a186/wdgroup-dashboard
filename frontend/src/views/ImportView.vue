<script setup lang="ts">
/**
 * 数据导入 / 导入记录页（顶部菜单「导入记录」）。
 *
 * 背景：看板里的数字默认来自演示种子数据，但实际运营中有些数据（预算、营业补录、
 * 外卖成本与结算、点评快照）需要人工从表格导入，另一些由业务系统后台产生。
 * 两类数据最终写入同一张事实表，所有指标都从事实表聚合，所以导入后看板数字会自动
 * 与后台数据综合计算，不需要额外“重算”按钮。
 *
 * 入口分工：导入的主入口是各看板卡片标题右侧的「导入」按钮（SectionImportButton），
 * 打开即对应这张卡片/模板，导完当前页自动刷新；本页保留作为集中入口，
 * 重点是下方「导入记录」（批次号、操作人、成功/失败行数、错误明细）供审计回溯。
 *
 * 流程分两步，避免填错一格污染整批数据：
 *   选择模板 → 下载模板 Excel / CSV → 上传文件 → 校验预览（不落库，逐行报错）→ 确认提交入库。
 * 提交后会写一条导入批次记录，并刷新概览页的“数据更新时间”。
 *
 * 权限：仅市场部 / 财务 / 管理员可导入，其他角色在后端会被 403 拒绝，这里直接提示。
 */
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '@/api'
import { useFilterStore } from '@/stores/filter'
import PanelCard from '@/components/PanelCard.vue'
import type { ImportBatch, ImportPreview, ImportSubmitResult } from '@/types'

const store = useFilterStore()

/** 与后端 IMPORT_ROLES 保持一致 */
const IMPORT_ROLES = ['mkt', 'fin', 'admin']
const canImport = computed(() => IMPORT_ROLES.includes(store.role))

type TemplateItem = {
  code: string
  name: string
  description: string
  // key 是 CSV 表头（中文列名），field 是字段名（预览行数据的键）
  // derived=true 的列由系统按 formula 自动计算，文件里不用填
  columns: Array<{
    key: string
    field: string
    required: boolean
    kind: string
    derived?: boolean
    formula?: string
  }>
  sample: Array<Record<string, string>>
}

const templates = ref<TemplateItem[]>([])
const loading = ref(false)
const selectedCode = ref('')
const selected = computed(() => templates.value.find((t) => t.code === selectedCode.value) || null)

/** 当前选择的待导入文件 */
const file = ref<File | null>(null)
const previewing = ref(false)
const submitting = ref(false)
const clearing = ref(false)
const preview = ref<ImportPreview | null>(null)
const result = ref<ImportSubmitResult | null>(null)
const errorMsg = ref('')
const batches = ref<ImportBatch[]>([])

/**
 * 预览表展示的行：把“系统计算”的派生列（如 实收 = 流水 − 优惠）用后端算好的值覆盖，
 * 用户看到的永远是系统将写入数据库的结果，而不是文件里可能乱填的值。
 */
const previewRows = computed<Array<Record<string, any>>>(() => {
  const rows = preview.value?.preview ?? []
  const computedKeys = preview.value?.computed?.columns ?? []
  if (!computedKeys.length) return rows
  const fieldOf = (key: string) => selected.value?.columns.find((c) => c.key === key)?.field || key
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
const batchesLoading = ref(false)

/**
 * 按同义列名（别名）识别出来的列，用于提示“店铺ID 已识别为 门店ID”。
 * 只列别名命中的项：标准列名命中时不打扰用户，避免每次都堆一屏无意义提示。
 */
const aliasHints = computed(() =>
  (preview.value?.column_mapping ?? []).filter((m) => m.via_alias)
)

/** 类型名转中文，便于阅读 */
const KIND_LABEL: Record<string, string> = {
  str: '文本',
  date: '日期（YYYY-MM-DD）',
  month: '月份（YYYY-MM）',
  int: '整数',
  float: '数值'
}

function selectTemplate(code: string) {
  selectedCode.value = code
  file.value = null
  preview.value = null
  result.value = null
  errorMsg.value = ''
}

/** 下载模板：Excel 或 CSV，直接新窗口打开后端地址 */
function downloadTemplate(format: 'csv' | 'xlsx' = 'csv') {
  if (!selected.value) return
  window.open(api.importTemplateUrl(selected.value.code, format), '_blank')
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

function clearFile() {
  file.value = null
  preview.value = null
  result.value = null
  errorMsg.value = ''
}

/** 第一步：校验预览（不入库） */
async function runPreview() {
  if (!selected.value || !file.value) {
    ElMessage.warning('请先选择模板并上传文件')
    return
  }
  previewing.value = true
  errorMsg.value = ''
  result.value = null
  try {
    preview.value = await api.importPreview(selected.value.code, file.value)
  } catch (error: any) {
    errorMsg.value = extractError(error)
  } finally {
    previewing.value = false
  }
}

/** 第二步：确认提交入库 */
async function runSubmit() {
  if (!selected.value || !file.value) return
  submitting.value = true
  errorMsg.value = ''
  try {
    result.value = await api.importSubmit(selected.value.code, file.value)
    if (result.value.failed_rows > 0 && result.value.success_rows === 0) {
      ElMessage.warning('本次没有成功入库的行，请根据错误信息修正后重试')
    } else {
      ElMessage.success(
        `导入完成：成功 ${result.value.success_rows} 行（新增 ${result.value.insert_rows}、更新 ${result.value.update_rows}），失败 ${result.value.failed_rows} 行`
      )
    }
    preview.value = null
    await loadBatches()
    // 通知其它页面（usePageData）数据已变化：用户从集中导入页导入后，切回看板无需手动刷新
    window.dispatchEvent(new CustomEvent('wd:data-imported'))
  } catch (error: any) {
    errorMsg.value = extractError(error)
  } finally {
    submitting.value = false
  }
}

/**
 * 清空全部事实数据：破坏性操作，必须先二次确认。
 * 清空后看板数字归零，维表（门店/品牌/平台）与账号保留，方便随后导入一份文件对比变化。
 */
async function runClear() {
  try {
    await ElMessageBox.confirm(
      '将清空全部事实数据（营业、外卖、会员、点评、预算等），门店/品牌等维表与账号会保留。清空后看板数字会归零，确定继续吗？',
      '清空全部数据',
      { type: 'warning', confirmButtonText: '确定清空', cancelButtonText: '取消' }
    )
  } catch {
    return // 用户取消
  }
  clearing.value = true
  errorMsg.value = ''
  try {
    const res = await api.importClear()
    ElMessage.success(`已清空 ${res.total} 行事实数据，可重新导入对照`)
    preview.value = null
    result.value = null
    file.value = null
    await loadBatches()
    // 清空后其它页面同样需要重建：否则切回看板仍是清空前的旧数据
    window.dispatchEvent(new CustomEvent('wd:data-imported'))
  } catch (error: any) {
    errorMsg.value = extractError(error)
    ElMessage.error(errorMsg.value)
  } finally {
    clearing.value = false
  }
}

/** 后端错误体统一为 {detail}，axios/自定义包装下取多层 structure */
function extractError(error: any): string {
  const data = error?.response?.data || error?.data || error
  if (typeof data?.detail === 'string') return data.detail
  if (typeof data?.message === 'string' && data.message !== 'ok') return data.message
  return error?.message || '操作失败'
}

async function loadTemplates() {
  loading.value = true
  try {
    templates.value = await api.importTemplates()
    if (!selectedCode.value && templates.value.length) {
      selectedCode.value = templates.value[0].code
    }
  } catch (error: any) {
    errorMsg.value = extractError(error)
  } finally {
    loading.value = false
  }
}

async function loadBatches() {
  batchesLoading.value = true
  try {
    batches.value = await api.importBatches()
  } catch {
    // 列表拉取失败不阻塞主流程
  } finally {
    batchesLoading.value = false
  }
}

onMounted(async () => {
  await loadTemplates()
  await loadBatches()
})
</script>

<template>
  <div v-loading="loading">
    <div v-if="!canImport" class="notice notice-warn">
      当前角色（{{ store.role }}）没有数据导入权限。数据导入仅限市场部、财务、管理员使用；
      如需导入请联系管理员，或在右上角切换演示角色。
    </div>

    <template v-else>
      <div class="notice notice-info mb12">
        <div class="notice-row">
          <div>
            导入入口在各看板卡片标题右侧的「导入」按钮（导完当前页自动刷新）；本页用于按模板集中导入与查看「导入记录」。
          </div>
          <el-tooltip content="清空全部事实数据（门店/品牌等维表和账号保留），清空后看板归零，再导入一份即可看到变化" placement="left">
            <el-button
              type="danger"
              size="small"
              :loading="clearing"
              @click="runClear"
            >清空全部数据</el-button>
          </el-tooltip>
        </div>
        <div class="mt10">
          导入的数据会与后台系统产生的事实数据写入同一张表，看板指标自动重新聚合计算。
          每条记录以「门店 / 日期或月份」为唯一键覆盖更新（有则更新、无则新增），
          同一批上传中校验不通过的行会被跳过并逐行提示，不会污染整批数据。
        </div>
      </div>

      <div class="import-layout">
        <!-- 左侧：模板列表 -->
        <PanelCard title="① 选择导入模板" :hint="`共 ${templates.length} 类`">
          <div class="tpl-list">
            <div
              v-for="tpl in templates"
              :key="tpl.code"
              class="tpl-item"
              :class="{ active: tpl.code === selectedCode }"
              @click="selectTemplate(tpl.code)"
            >
              <div class="tpl-name">{{ tpl.name }}</div>
              <div class="tpl-desc">{{ tpl.description }}</div>
            </div>
          </div>
        </PanelCard>

        <!-- 右侧：模板详情 + 上传 + 预览/结果 -->
        <div class="import-main">
          <PanelCard v-if="selected" :title="selected.name" hint="列名固定，按表头匹配，列顺序可变">
            <template #actions>
              <el-button size="small" @click="downloadTemplate('xlsx')">下载模板 Excel</el-button>
              <el-button size="small" @click="downloadTemplate('csv')">下载模板 CSV</el-button>
            </template>

            <div class="tpl-meta">
              <div class="tpl-meta-desc">{{ selected.description }}</div>
              <table class="col-table">
                <thead>
                  <tr>
                    <th>列名（表头）</th>
                    <th>是否必填</th>
                    <th>类型</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="col in selected.columns" :key="col.key">
                    <td>
                      <code>{{ col.key }}</code>
                      <span v-if="col.derived" class="derived-tag">系统计算</span>
                      <div v-if="col.derived && col.formula" class="formula-text">{{ col.formula }}</div>
                    </td>
                    <td>
                      <template v-if="col.derived">不用填</template>
                      <template v-else>{{ col.required ? '必填' : '选填' }}</template>
                    </td>
                    <td>{{ KIND_LABEL[col.kind] || col.kind }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="selected.sample.length" class="sample-box">
                <div class="sample-title">示例行</div>
                <div v-for="(row, i) in selected.sample" :key="i" class="sample-row">
                  {{ selected.columns.map((c) => `${c.key}=${row[c.key] ?? ''}`).join('　') }}
                </div>
              </div>
            </div>
          </PanelCard>

          <PanelCard v-if="selected" class="mt12" title="② 上传文件并校验" hint="不会立刻入库，先预览">
            <div class="upload-row">
              <el-upload
                :auto-upload="false"
                :show-file-list="false"
                accept=".xlsx,.xlsm,.csv,.txt"
                :on-change="onFileChange"
              >
                <el-button type="primary">选择文件</el-button>
              </el-upload>
              <span v-if="file" class="file-name">{{ file.name }}（{{ (file.size / 1024).toFixed(1) }} KB）</span>
              <span v-else class="file-hint">支持 .xlsx（Excel）或 .csv / .txt（UTF-8 编码）</span>
              <el-button v-if="file" link @click="clearFile">清除</el-button>
              <div style="flex: 1"></div>
              <el-button :disabled="!file" :loading="previewing" @click="runPreview">校验预览</el-button>
            </div>

            <div v-if="errorMsg" class="notice notice-err mt12">{{ errorMsg }}</div>

            <!-- 预览结果 -->
            <template v-if="preview">
              <div class="prev-stats mt12">
                <span>共 <b>{{ preview.total_rows }}</b> 行</span>
                <span class="ok">可导入 <b>{{ preview.valid_rows }}</b> 行</span>
                <span v-if="preview.error_rows" class="err">错误 <b>{{ preview.error_rows }}</b> 行</span>
                <span v-if="preview.skipped_rows" class="muted">已忽略 <b>{{ preview.skipped_rows }}</b> 行（汇总/无门店行）</span>
              </div>

              <div v-if="preview.skipped?.length" class="skip-tip mt10">
                <div v-for="s in preview.skipped" :key="s.row_no" class="skip-line">
                  第 {{ s.row_no }} 行：{{ s.message }}
                </div>
              </div>

              <div v-if="aliasHints.length" class="alias-tip mt10">
                <div class="alias-title">列名已自动识别（外部系统的叫法与模板不同也可以直接导入）</div>
                <div v-for="h in aliasHints" :key="h.field" class="alias-line">
                  「{{ h.header }}」→ 按「{{ h.template_key }}」处理
                </div>
              </div>

              <div v-if="preview.errors.length" class="err-box mt10">
                <div class="err-title">错误明细（前 {{ preview.errors.length }} 条）</div>
                <div v-for="err in preview.errors" :key="`${err.row_no}-${err.message}`" class="err-row">
                  第 {{ err.row_no }} 行：{{ err.message }}
                </div>
              </div>

              <template v-if="preview.valid_rows > 0">
                <div class="prev-title mt12">数据预览（前 10 行，格式已校验通过）</div>
                <el-table :data="previewRows" size="small" max-height="320">
                  <el-table-column
                    v-for="col in selected.columns"
                    :key="col.field"
                    :prop="col.field"
                    :label="col.derived ? `${col.key}（系统计算）` : col.key"
                    min-width="120"
                  >
                    <template #default="{ row }">
                      <span v-if="col.derived" class="computed-val">{{ row[col.field] ?? '—' }}</span>
                      <template v-else>{{ row[col.field] ?? '' }}</template>
                    </template>
                  </el-table-column>
                </el-table>
                <div class="submit-row">
                  <el-button type="primary" :loading="submitting" @click="runSubmit">
                    确认导入 {{ preview.valid_rows }} 行
                  </el-button>
                </div>
              </template>
            </template>

            <!-- 提交结果 -->
            <div v-if="result" class="result-box mt12">
              <div class="result-title">导入完成 · 批次号 {{ result.batch_no }}</div>
              <div class="prev-stats">
                <span>总行数 <b>{{ result.total_rows }}</b></span>
                <span class="ok">成功 <b>{{ result.success_rows }}</b>（新增 {{ result.insert_rows }} / 更新 {{ result.update_rows }}）</span>
                <span v-if="result.failed_rows" class="err">失败 <b>{{ result.failed_rows }}</b></span>
              </div>
              <div v-if="result.errors.length" class="err-box mt10">
                <div class="err-title">失败行错误（前 {{ result.errors.length }} 条）</div>
                <div v-for="err in result.errors" :key="`${err.row_no}-${err.message}`" class="err-row">
                  第 {{ err.row_no }} 行：{{ err.message }}
                </div>
              </div>
              <div class="result-note mt10">
                数据已入库，各看板页面刷新后即按新数据重新聚合。可到「首页经营总览 → 数据更新时间」查看该数据域的更新时间。
              </div>
            </div>
          </PanelCard>
        </div>
      </div>

      <!-- 导入批次记录 -->
      <PanelCard class="mt12" title="导入记录" hint="最近 30 条">
        <template #actions>
          <el-button size="small" @click="loadBatches" :loading="batchesLoading">刷新</el-button>
        </template>
        <el-table :data="batches" size="small" max-height="360" v-loading="batchesLoading">
          <el-table-column prop="batch_no" label="批次号" width="180" />
          <el-table-column prop="template_name" label="模板" min-width="160" />
          <el-table-column prop="file_name" label="文件名" min-width="140" />
          <el-table-column prop="user_name" label="操作人" width="110" />
          <el-table-column label="总/成功/失败" width="130" align="center">
            <template #default="{ row }">
              {{ row.total_rows }} / {{ row.success_rows }} / {{ row.failed_rows }}
            </template>
          </el-table-column>
          <el-table-column label="状态" width="90" align="center">
            <template #default="{ row }">
              <span class="status" :class="row.status === 'success' ? 'status-ok' : row.status === 'partial' ? 'status-pending' : 'status-missing'">
                {{ row.status === 'success' ? '成功' : row.status === 'partial' ? '部分成功' : '失败' }}
              </span>
            </template>
          </el-table-column>
          <el-table-column prop="created_at" label="导入时间" width="170" />
        </el-table>
      </PanelCard>
    </template>
  </div>
</template>

<style scoped>
.mb12 { margin-bottom: 12px; }

/* 提示行左右布局：左侧说明文字、右侧清空按钮 */
.notice-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.import-layout {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}

.tpl-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tpl-item {
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.15s;
}

.tpl-item:hover { border-color: var(--accent); }
.tpl-item.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.tpl-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
}

.tpl-desc {
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--muted);
  line-height: 1.5;
}

.tpl-meta-desc {
  font-size: 12px;
  color: var(--muted);
  line-height: 1.6;
  margin-bottom: 8px;
}

.col-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.col-table th,
.col-table td {
  border: 1px solid var(--line);
  padding: 5px 8px;
  text-align: left;
}

.col-table th {
  background: #f7f9fc;
  color: var(--muted-2);
  font-weight: 600;
}

.col-table code {
  font-size: 12px;
  color: var(--accent);
}

.derived-tag {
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

.formula-text {
  margin-top: 2px;
  font-size: 11px;
  color: var(--muted);
}

.computed-val {
  color: #1f5fbf;
  font-weight: 600;
}

.sample-box {
  margin-top: 8px;
  padding: 8px 10px;
  background: #f7f9fc;
  border-radius: 6px;
  font-size: 11.5px;
  color: var(--muted);
}

.sample-title { font-weight: 600; margin-bottom: 4px; }
.sample-row { line-height: 1.7; }

.upload-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.file-name { font-size: 12px; color: var(--text); }
.file-hint { font-size: 12px; color: var(--muted-2); }

.prev-stats {
  display: flex;
  gap: 18px;
  font-size: 12.5px;
  color: var(--muted);
}

.prev-stats b { font-size: 14px; }
.prev-stats .ok b { color: #1a7f37; }
.prev-stats .err b { color: #b42318; }

.err-box {
  padding: 8px 10px;
  background: #fdf0ee;
  border: 1px solid #f6d3cd;
  border-radius: 6px;
  max-height: 160px;
  overflow: auto;
}

.err-title {
  font-size: 12px;
  font-weight: 600;
  color: #a3392b;
  margin-bottom: 4px;
}

.err-row {
  font-size: 12px;
  color: #a3392b;
  line-height: 1.7;
}

.prev-title { font-size: 12px; color: var(--muted-2); margin-bottom: 6px; }

/* 列名自动识别提示：中性信息色，避免与错误提示混淆 */
.alias-tip {
  padding: 9px 12px;
  background: #f4f8ff;
  border: 1px solid #d9e6fb;
  border-radius: 9px;
}

.alias-title {
  font-size: 12px;
  font-weight: 600;
  color: #1c4e9d;
  margin-bottom: 4px;
}

.alias-line {
  font-size: 12px;
  color: #1c4e9d;
  line-height: 1.7;
}

.submit-row {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.result-box {
  padding: 10px 12px;
  background: #f2fbf4;
  border: 1px solid #cbe9d0;
  border-radius: 8px;
}

.result-title {
  font-size: 13px;
  font-weight: 600;
  color: #1a7f37;
  margin-bottom: 6px;
}

.result-note { font-size: 12px; color: var(--muted); line-height: 1.6; }

/* 自动忽略行（汇总/无门店）提示：灰色中性，与红色错误区分 */
.skip-tip {
  padding: 8px 12px;
  background: #f6f7f9;
  border: 1px solid #e3e6eb;
  border-radius: 8px;
}

.skip-line {
  font-size: 12px;
  color: var(--muted);
  line-height: 1.7;
}
</style>
