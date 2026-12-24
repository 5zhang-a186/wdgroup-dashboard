<script setup lang="ts">
/**
 * 营销与口碑。
 * 重点：活动档期效果（等长同星期窗口对比）、星级与分项、差评主题、公众号净增。
 *
 * 口径提示：
 * - 活动效果必须用“等长同星期”窗口对比（如活动 7 天 vs 活动前 7 天），否则周内节律会污染结论；
 * - 星级/评价数取区间内最新一期平台快照（不是区间求和），集团分按评价量加权；
 * - 差评主题为 AI 归纳结果，页面需保留“待人工复核”的提示，不得直接作为对外结论。
 */
import { computed, ref } from 'vue'
import { api } from '@/api'
import { usePageData } from '@/composables/usePageData'
import { barOption, hBarOption } from '@/utils/charts'
import { fmtInt, fmtPercent } from '@/utils/format'
import BaseChart from '@/components/BaseChart.vue'
import DataTable, { type TableColumn } from '@/components/DataTable.vue'
import DetailDrawer from '@/components/DetailDrawer.vue'
import KpiCard from '@/components/KpiCard.vue'
import PanelCard from '@/components/PanelCard.vue'
import SectionExportButton from '@/components/SectionExportButton.vue'

const { data, loading, error } = usePageData(api.reviews)

const drawerVisible = ref(false)
const drawerType = ref('review')
const drawerTitle = ref('门店评价快照明细')

const activityColumns: TableColumn[] = [
  { key: 'activity_name', label: '活动', minWidth: 160 },
  { key: 'brand_name', label: '品牌', width: 90 },
  { key: 'period', label: '档期', minWidth: 190 },
  { key: 'channel', label: '渠道', width: 80 },
  { key: 'bearer', label: '补贴承担', width: 130 },
  { key: 'net_change', label: '实收变化', type: 'delta', align: 'right', width: 100 },
  { key: 'guest_change', label: '客流变化', type: 'delta', align: 'right', width: 100 },
  { key: 'discount_change', label: '优惠变化', type: 'delta', align: 'right', width: 100 }
]

const themeOption = computed(() =>
  hBarOption({
    labels: (data.value?.review.themes || []).map((item) => item.theme),
    values: (data.value?.review.themes || []).map((item) => item.count),
    color: '#c0392b'
  })
)

const wechatOption = computed(() =>
  barOption({
    labels: (data.value?.wechat || []).map((item) => item.month.slice(2)),
    series: [{ name: '净增', data: (data.value?.wechat || []).map((item) => item.net), color: '#1f5fbf' }]
  })
)

const storeColumns: TableColumn[] = [
  { key: 'store_name', label: '门店', minWidth: 170 },
  { key: 'rating', label: '星级', type: 'number', align: 'right', width: 80 },
  { key: 'review_count', label: '评价量', type: 'int', align: 'right', width: 90 },
  { key: 'bad_count', label: '差评数', type: 'int', align: 'right', width: 90 },
  { key: 'bad_rate', label: '差评率', type: 'percent', align: 'right', width: 90 }
]

const dims = computed(() => Object.entries(data.value?.review.dims || {}))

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
        <SectionExportButton page="marketing" section="kpi" label="导出核心指标" />
      </div>

      <div class="grid g23 mt12">
        <PanelCard title="活动档期效果" hint="活动期 vs 之前等长、星期结构可比的周期" page="marketing" section="activities">
          <template #actions>
            <el-button size="small" @click="openDetail('activity', '活动档期台账')">活动台账</el-button>
          </template>
          <DataTable :columns="activityColumns" :rows="data.activities" :max-height="280" />
        </PanelCard>

        <PanelCard title="评分分项" :hint="`快照 ${data.review.snapshot_date || '—'} · 满分 5 分`" import-template="review">
          <div class="dim-list">
            <div v-for="[name, value] in dims" :key="name" class="meter">
              <span class="dim-name">{{ name }}</span>
              <span class="bar">
                <i :style="{ width: `${Math.max(0, ((value || 0) - 3.5) / 1.5) * 100}%`, background: '#0F766E' }"></i>
              </span>
              <span class="val">{{ value === null ? '—' : Number(value).toFixed(2) }}</span>
            </div>
          </div>
          <div class="bad-stores mt12">
            <div class="bad-title">差评率最高的 3 家门店</div>
            <div
              v-for="row in data.stores.slice().sort((a, b) => (b.bad_rate || 0) - (a.bad_rate || 0)).slice(0, 3)"
              :key="row.store_id"
              class="bad-row"
            >
              <span class="bad-name">{{ row.store_name }}</span>
              <span class="bad-value">{{ fmtPercent(row.bad_rate) }} · {{ fmtInt(row.review_count) }} 条</span>
            </div>
          </div>
        </PanelCard>
      </div>

      <div class="grid g3 mt12">
        <PanelCard title="差评主题分布" hint="AI 归纳，待人工复核" page="marketing" section="review_themes" import-template="review">
          <template #actions>
            <el-button size="small" @click="openDetail('review', '门店评价快照明细')">评价明细</el-button>
          </template>
          <BaseChart :option="themeOption" :height="220" />
        </PanelCard>

        <PanelCard title="公众号净增（近 6 个月）" hint="人" page="marketing" section="wechat" import-template="wechat">
          <BaseChart :option="wechatOption" :height="220" />
        </PanelCard>

        <PanelCard title="门店口碑" hint="按星级升序" page="marketing" section="review_stores" import-template="review">
          <DataTable :columns="storeColumns" :rows="data.stores.slice(0, 8)" :max-height="220" />
        </PanelCard>
      </div>
    </template>

    <DetailDrawer v-model="drawerVisible" :detail-type="drawerType" :title="drawerTitle" />
  </div>
</template>

<style scoped>
.dim-name {
  color: var(--ink-2);
  white-space: nowrap;
}

.bad-title {
  font-size: 11.5px;
  color: var(--muted);
  margin-bottom: 6px;
}

.bad-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 11.5px;
  padding: 3px 0;
}

.bad-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bad-value {
  color: var(--muted);
  white-space: nowrap;
}
</style>
