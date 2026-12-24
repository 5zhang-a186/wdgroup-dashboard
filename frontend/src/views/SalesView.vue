<script setup lang="ts">
/**
 * 经营与折扣。
 * 重点：预算完成/缺口/剩余日均目标、折扣结构、门店同比环比与预算达成。
 *
 * 口径提示：
 * - 预算为月度下发，跨半月/整月比较时会按“区间覆盖自然日 / 当月自然日”折算，页面同时展示时间进度，
 *   完成率必须与时间进度并排看，单独一个完成率没有意义；
 * - 同比只取可比门店，环比是“上一个等长区间”，两者分母不同，不可混用；
 * - 剩余日均目标 = 缺口 / 剩余天数，剩余天数为 0 时显示“—”。
 */
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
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
import SectionImportButton from '@/components/SectionImportButton.vue'

const store = useFilterStore()
const route = useRoute()
const router = useRouter()
const { data, loading, error } = usePageData(api.sales)

/**
 * 是否来自首页门店排行下钻（路由 query 带 from=overview）。
 * 本页头部据此显示“返回总览”按钮：点击后回到总览并退出下钻状态，
 * 解决用户“点进门店之后回不去”的反馈（筛选栏与面包屑也各有出口，这里是最贴近上下文的一个）。
 */
const fromOverview = computed(() => route.query.from === 'overview')

function backToOverview() {
  store.backToGroup()
  router.push('/overview')
}

const drawerVisible = ref(false)
const drawerType = ref('store_daily')
const drawerTitle = ref('门店日报明细')

const trend = computed(() => {
  const points = data.value?.trend || []
  const step = points.length > 40 ? Math.ceil(points.length / 40) : 1
  const labels: string[] = []
  const net: number[] = []
  const gross: number[] = []
  const guests: number[] = []
  for (let index = 0; index < points.length; index += step) {
    const chunk = points.slice(index, index + step)
    labels.push(chunk[0].date.slice(5))
    net.push(chunk.reduce((sum, item) => sum + item.net, 0))
    gross.push(chunk.reduce((sum, item) => sum + item.gross, 0))
    guests.push(chunk.reduce((sum, item) => sum + item.guests, 0))
  }
  return { labels, net, gross, guests }
})

const saleOption = computed(() =>
  lineOption({
    labels: trend.value.labels,
    series: [
      { name: '实收', data: trend.value.net, color: '#1f5fbf' },
      { name: '流水', data: trend.value.gross, color: '#9db8e8' }
    ],
    money: true
  })
)

const guestOption = computed(() =>
  lineOption({
    labels: trend.value.labels,
    series: [{ name: '客流', data: trend.value.guests, color: '#0F766E' }]
  })
)

/** 折扣结构按品牌堆叠：分类固定顺序，颜色稳定 */
const MIX_COLORS: Record<string, string> = {
  会员折扣: '#1f5fbf',
  优惠券: '#3aa0a0',
  外卖活动: '#B45309',
  平台补贴: '#7C3AED',
  政府补贴: '#0F766E',
  其他: '#9aa3b2'
}

const mixOption = computed(() => {
  const brands = data.value?.brand_discount_mix || []
  const categories = Array.from(
    new Set(brands.flatMap((brand) => Object.keys(brand.mix || {})))
  )
  return barOption({
    labels: brands.map((brand) => brand.brand_name),
    series: categories.map((category) => ({
      name: category,
      data: brands.map((brand) => brand.mix?.[category] || 0),
      color: MIX_COLORS[category] || '#9aa3b2'
    })),
    stacked: true,
    money: true
  })
})

const storeColumns: TableColumn[] = [
  { key: 'store_name', label: '门店', minWidth: 170 },
  { key: 'brand_name', label: '品牌', width: 90 },
  { key: 'net_amount', label: '实收', type: 'money', align: 'right', width: 110 },
  { key: 'yoy', label: '同比', type: 'delta', align: 'right', width: 80 },
  { key: 'mom', label: '环比', type: 'delta', align: 'right', width: 80 },
  { key: 'guest_count', label: '客流', type: 'int', align: 'right', width: 90 },
  { key: 'ticket', label: '人均', type: 'number', align: 'right', width: 80 },
  { key: 'disc_rate', label: '折扣率', type: 'percent', align: 'right', width: 90 },
  { key: 'budget_rate', label: '预算完成率', type: 'percent', align: 'right', width: 110 },
  { key: 'status', label: '状态', type: 'status', align: 'center', width: 110 }
]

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
      <div v-if="fromOverview" class="drill-back-bar">
        <el-button size="small" type="primary" plain @click="backToOverview">← 返回经营总览</el-button>
        <span class="drill-back-tip">当前为下钻到单个门店的视图，返回总览可恢复集团视角</span>
      </div>
      <div class="grid g4">
        <KpiCard v-for="item in data.kpi.slice(0, 4)" :key="item.label" :kpi="item" />
      </div>
      <div class="grid g4 mt12">
        <KpiCard v-for="item in data.kpi.slice(4)" :key="item.label" :kpi="item" />
      </div>
      <div class="kpi-export-row">
        <SectionExportButton page="sales" section="kpi" label="导出核心指标" />
      </div>

      <div class="grid g2 mt12">
        <PanelCard title="实收与流水趋势" hint="实收＝流水－优惠" page="sales" section="trend" import-template="sales_patch">
          <BaseChart :option="saleOption" :height="232" />
        </PanelCard>
        <PanelCard title="客流趋势" hint="人次" page="sales" section="trend" import-template="sales_patch">
          <BaseChart :option="guestOption" :height="232" />
        </PanelCard>
      </div>

      <div class="grid g32 mt12">
        <PanelCard title="折扣结构（按品牌）" hint="元 · 平台/政府补贴单列" page="sales" section="discount_mix" import-template="sales_patch">
          <BaseChart :option="mixOption" :height="240" />
          <div class="mix-legend">
            <span v-for="(color, name) in MIX_COLORS" :key="name">
              <i :style="{ background: color }"></i>{{ name }}
            </span>
          </div>
        </PanelCard>

        <PanelCard title="门店同比 / 环比 / 预算达成" hint="比率按门店分子分母重算" page="sales" section="stores" import-template="sales_patch">
          <template #actions>
            <el-button size="small" @click="openDetail('store_daily', '门店日报明细')">门店日报</el-button>
            <el-button size="small" @click="openDetail('discount', '优惠分类明细')">优惠明细</el-button>
          </template>
          <DataTable :columns="storeColumns" :rows="data.stores" :max-height="380" />
        </PanelCard>
      </div>

      <div class="notice notice-warn mt12" style="display: flex; align-items: center; gap: 12px">
        <SectionImportButton template-code="budget" label="导入预算" />
        <SectionExportButton page="sales" section="budget" label="导出预算" />
        <div>
          <b>预算口径</b>：预算 {{ fmtMoney(data.budget.budget) }} 元，完成率
          {{ fmtPercent(data.budget.completion) }}，缺口 {{ fmtMoney(data.budget.gap) }} 元，
          剩余 {{ data.budget.remain_days }} 天，剩余日均目标 {{ fmtMoney(data.budget.daily_target) }} 元；
          含成本或费用口径的指标标注“待财务确认”。
        </div>
      </div>
    </template>

    <DetailDrawer v-model="drawerVisible" :detail-type="drawerType" :title="drawerTitle" />
  </div>
</template>

<style scoped>
.drill-back-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  padding: 7px 10px;
  border: 1px solid #cfe0f5;
  background: #f2f7fe;
  border-radius: 8px;
}

.drill-back-tip {
  font-size: 11px;
  color: var(--muted);
}

.mix-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 11px;
  color: var(--muted);
  margin-top: 6px;
}

.mix-legend i {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 3px;
  margin-right: 4px;
  vertical-align: -1px;
}
</style>
