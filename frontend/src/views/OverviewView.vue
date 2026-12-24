<script setup lang="ts">
/**
 * 首页经营总览。
 *
 * 结构：KPI → 同比口径说明 → 趋势/更新时间 → 品牌对比 → 门店排行/异常清单。
 * 交互：点击门店行或品牌柱下钻，筛选状态写入全局 store，其他页面自动沿用。
 *
 * 口径要点：同比数字固定来自“可比门店”，KPI 旁必须展示可比门店数与排除数（含逐店原因），
 * 不能只给一个同比百分比；缺失成本/结算的门店以状态标记提示，不并入毛利率分母。
 */
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/api'
import { usePageData } from '@/composables/usePageData'
import { useFilterStore } from '@/stores/filter'
import { barOption, lineOption } from '@/utils/charts'
import { fmtMoney, fmtPercent } from '@/utils/format'
import BaseChart from '@/components/BaseChart.vue'
import DataTable, { type TableColumn } from '@/components/DataTable.vue'
import DetailDrawer from '@/components/DetailDrawer.vue'
import KpiCard from '@/components/KpiCard.vue'
import PanelCard from '@/components/PanelCard.vue'
import SectionExportButton from '@/components/SectionExportButton.vue'

const store = useFilterStore()
const router = useRouter()
const { data, loading, error } = usePageData(api.overview)

const drawerVisible = ref(false)
const drawerType = ref('store_daily')
const drawerTitle = ref('门店日报明细')

/**
 * 趋势：超过 40 个点时按等分合并，避免 x 轴拥挤。
 * 合并是“分段求和”而不是抽样，保证折线总量与 KPI 一致；标签取每组第一个日期，仅作定位用。
 */
const trend = computed(() => {
  const points = data.value?.trend || []
  if (points.length <= 40) {
    return { labels: points.map((p) => p.date.slice(5)), net: points.map((p) => p.net), guests: points.map((p) => p.guests) }
  }
  const step = Math.ceil(points.length / 40)
  const labels: string[] = []
  const net: number[] = []
  const guests: number[] = []
  for (let index = 0; index < points.length; index += step) {
    const chunk = points.slice(index, index + step)
    labels.push(chunk[0].date.slice(5))
    net.push(chunk.reduce((sum, item) => sum + item.net, 0))
    guests.push(chunk.reduce((sum, item) => sum + item.guests, 0))
  }
  return { labels, net, guests }
})

const netOption = computed(() =>
  lineOption({
    labels: trend.value.labels,
    series: [{ name: '实收', data: trend.value.net, color: '#1f5fbf', area: true }],
    money: true
  })
)

const guestOption = computed(() =>
  lineOption({
    labels: trend.value.labels,
    series: [{ name: '客流', data: trend.value.guests, color: '#0F766E', area: true }]
  })
)

const brandOption = computed(() =>
  barOption({
    labels: (data.value?.brands || []).map((b) => b.brand_name),
    series: [{ name: '实收', data: (data.value?.brands || []).map((b) => b.net_amount), color: '#1f5fbf' }],
    money: true
  })
)

const rankingColumns: TableColumn[] = [
  { key: 'rank', label: '排名', type: 'text', align: 'center', width: 60 },
  { key: 'store_name', label: '门店', minWidth: 160 },
  { key: 'brand_name', label: '品牌', width: 90 },
  { key: 'net_amount', label: '实收', type: 'money', align: 'right', width: 110 },
  { key: 'yoy', label: '同比', type: 'delta', align: 'right', width: 80 },
  { key: 'guest_count', label: '客流', type: 'int', align: 'right', width: 90 },
  { key: 'ticket', label: '人均', type: 'number', align: 'right', width: 80 },
  { key: 'disc_rate', label: '折扣率', type: 'percent', align: 'right', width: 90 },
  { key: 'status', label: '状态', type: 'status', align: 'center', width: 110 }
]

/**
 * 点击门店行：下钻并跳到经营页看明细。
 * 下钻后筛选栏会出现“回到集团视角”按钮（见 FilterBar.vue），且顶部面包屑也可点回；
 * 这里再给一条保底出口：路由 query 带上 from=overview，经营页头部据此渲染“返回总览”按钮。
 * 注意：路由守卫按 fullPath 同步写 query（见 App.vue 的 watch），这里传完整路径字符串确保 from 生效。
 */
function drillStore(row: Record<string, any>) {
  store.drillStore(row.store_id)
  router.push({ path: '/sales', query: { from: 'overview' } })
}

/** 点击品牌柱：切到该品牌 */
function drillBrand(label: string) {
  const brand = data.value?.brands.find((b) => b.brand_name === label)
  if (!brand) return
  store.brand = brand.brand_id
  store.region = 'ALL'
  store.store = 'ALL'
}

function openDetail(type: string, title: string) {
  drawerType.value = type
  drawerTitle.value = title
  drawerVisible.value = true
}
</script>

<template>
  <div v-loading="loading">
    <div v-if="error" class="notice notice-err">{{ error }}</div>

    <template v-if="data">
      <div class="grid g6">
        <KpiCard v-for="item in data.kpi" :key="item.label" :kpi="item" />
      </div>
      <div class="kpi-export-row">
        <SectionExportButton page="overview" section="kpi" label="导出核心指标" />
      </div>

      <div class="notice notice-info mt12">
        <div>
          <b>同比口径</b>：本期 {{ data.meta.period }} 对比 {{ data.comparable.prior_period }}，
          参与同比的可比门店 <b>{{ data.comparable.count }}</b> 家，
          <template v-if="data.comparable.excluded_count">
            排除 <b>{{ data.comparable.excluded_count }}</b> 家（
            {{ data.comparable.excluded.map((item) => `${item.store_name}：${item.reason}`).join('；') }}）
          </template>
          。集团与品牌的比率均由汇总分子/分母重算；环比较上一等长周期。
        </div>
      </div>

      <div class="grid g23 mt12">
        <PanelCard title="实收趋势" hint="按日汇总" page="overview" section="trend" import-template="sales_patch">
          <BaseChart :option="netOption" :height="228" />
        </PanelCard>
        <PanelCard title="数据更新时间" hint="按数据域展示，避免用单一时间掩盖延迟" page="overview" section="freshness">
          <template #actions>
            <el-button size="small" @click="router.push('/import')">导入记录</el-button>
          </template>
          <div class="time-list">
            <div v-for="row in data.freshness" :key="row.domain" class="time-row">
              <div class="d">{{ row.domain_name }}</div>
              <div class="n">{{ row.note }}</div>
              <div class="t">{{ row.etl_time || '—' }}</div>
            </div>
          </div>
        </PanelCard>
      </div>

      <div class="grid g2 mt12">
        <PanelCard title="客流趋势" hint="按日汇总" page="overview" section="trend" import-template="sales_patch">
          <BaseChart :option="guestOption" :height="228" />
        </PanelCard>
        <PanelCard title="品牌实收对比" hint="点击下方品牌名可下钻" page="overview" section="brands" import-template="sales_patch">
          <BaseChart :option="brandOption" :height="228" />
          <div class="brand-click-hint">
            <el-button
              v-for="brand in data.brands"
              :key="brand.brand_id"
              size="small"
              link
              @click="drillBrand(brand.brand_name)"
            >
              {{ brand.brand_name }} {{ fmtMoney(brand.net_amount) }}
            </el-button>
          </div>
        </PanelCard>
      </div>

      <div class="grid g23 mt12">
        <PanelCard title="门店实收排行 Top 10" hint="点击行下钻到门店" page="overview" section="ranking" import-template="sales_patch">
          <template #actions>
            <el-button size="small" @click="openDetail('store_daily', '门店日报明细')">门店日报</el-button>
          </template>
          <DataTable
            :columns="rankingColumns"
            :rows="data.ranking"
            :max-height="360"
            clickable
            @row-click="drillStore"
          />
        </PanelCard>

        <PanelCard title="数据异常与状态清单" hint="缺失、待补、拆分不一致不做静默处理" page="overview" section="anomalies">
          <div class="anomaly-list">
            <div v-for="(row, index) in data.anomalies" :key="index" class="anomaly-row">
              <span class="anomaly-date">{{ row.date }}</span>
              <span class="status" :class="row.level === 'err' ? 'status-missing' : row.level === 'mismatch' ? 'status-mismatch' : row.level === 'closed' ? 'status-closed' : 'status-pending'">
                {{ row.type }}
              </span>
              <span class="anomaly-text">{{ row.store_name }} · {{ row.detail }}</span>
            </div>
            <div v-if="!data.anomalies.length" class="empty">本期无异常</div>
          </div>

          <div class="flag-summary mt12">
            <div class="flag">
              <span class="flag-label">外卖不适用</span>
              <span class="flag-value">{{ data.status_flags.not_applicable_stores.length }} 家</span>
            </div>
            <div class="flag">
              <span class="flag-label">成本待补</span>
              <span class="flag-value">{{ data.status_flags.pending_cost_stores.length }} 家</span>
            </div>
            <div class="flag">
              <span class="flag-label">结算缺失</span>
              <span class="flag-value">{{ data.status_flags.pending_settle_stores.length }} 家</span>
            </div>
            <div class="flag">
              <span class="flag-label">成本覆盖率</span>
              <span class="flag-value">{{ fmtPercent(data.status_flags.cost_coverage) }}</span>
            </div>
          </div>
        </PanelCard>
      </div>
    </template>

    <DetailDrawer v-model="drawerVisible" :detail-type="drawerType" :title="drawerTitle" />
  </div>
</template>

<style scoped>
.anomaly-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 7px 0;
  border-bottom: 1px dashed var(--line-2);
}

.anomaly-date {
  min-width: 88px;
  color: var(--muted-2);
  font-size: 11.5px;
}

.anomaly-text {
  font-size: 12px;
  color: var(--ink-2);
}

.flag-summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.flag {
  display: flex;
  justify-content: space-between;
  border: 1px solid var(--line-2);
  border-radius: 8px;
  padding: 7px 10px;
  background: #fcfdff;
  font-size: 11.5px;
}

.flag-label {
  color: var(--muted);
}

.flag-value {
  font-weight: 600;
}

.brand-click-hint {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}
</style>
