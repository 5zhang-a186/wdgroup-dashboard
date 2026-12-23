<script setup lang="ts">
/**
 * 外卖与毛利。
 * 重点：平台对比、毛利率与成本覆盖率、扣费后贡献率；无权限时成本列整列隐藏。
 * “不适用/待补”由后端状态字段驱动，页面不做前端推断。
 *
 * 列裁剪规则：成本相关列（佣金/配送费/毛利率/贡献率）由 canViewCost 决定是否加入表格；
 * 这是展示层裁剪，后端仍会按角色二次校验并可能直接不返回这些字段，因此页面不得自行用 0 去补缺失列。
 * 毛利率分母是“成本已覆盖部分的净销售额”，贡献率分母是“已结算部分的净销售额”，
 * 两者都必须同时展示成本覆盖率/结算状态，否则单看百分数会误判。
 */
import { computed, ref } from 'vue'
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
const { data, loading, error } = usePageData(api.delivery)

const drawerVisible = ref(false)
const drawerType = ref('delivery_order')
const drawerTitle = ref('外卖订单明细')

const canCost = computed(() => store.canViewCost)

const platformColumns = computed<TableColumn[]>(() => {
  const base: TableColumn[] = [
    { key: 'platform_name', label: '平台', minWidth: 120 },
    { key: 'revenue', label: '营业额', type: 'money', align: 'right', width: 110 },
    { key: 'orders', label: '单量', type: 'int', align: 'right', width: 90 },
    { key: 'avg_amount', label: '单均', type: 'number', align: 'right', width: 90 }
  ]
  if (canCost.value) {
    base.push(
      { key: 'commission', label: '平台佣金', type: 'money', align: 'right', width: 110 },
      { key: 'ship_fee', label: '商家配送费', type: 'money', align: 'right', width: 120 },
      { key: 'gross_margin', label: '毛利率', type: 'percent', align: 'right', width: 90 },
      { key: 'contrib_rate', label: '贡献率', type: 'percent', align: 'right', width: 90 }
    )
  }
  base.push({ key: 'cost_coverage', label: '成本覆盖', type: 'percent', align: 'right', width: 100 })
  return base
})

const storeColumns = computed<TableColumn[]>(() => {
  const base: TableColumn[] = [
    { key: 'store_name', label: '门店', minWidth: 170 },
    { key: 'revenue', label: '外卖营业额', type: 'money', align: 'right', width: 120 },
    { key: 'orders', label: '单量', type: 'int', align: 'right', width: 80 },
    { key: 'avg_amount', label: '单均', type: 'number', align: 'right', width: 80 },
    { key: 'revenue_share', label: '营收占比', type: 'percent', align: 'right', width: 100 }
  ]
  if (canCost.value) {
    base.push(
      { key: 'net_sales', label: '净销售额', type: 'money', align: 'right', width: 110 },
      { key: 'gross_margin', label: '毛利率', type: 'percent', align: 'right', width: 90 },
      { key: 'contrib_rate', label: '贡献率', type: 'percent', align: 'right', width: 90 }
    )
  }
  base.push({ key: 'status', label: '状态', type: 'status', align: 'center', width: 110 })
  return base
})

const marginOption = computed(() => {
  const trend = data.value?.margin_trend || []
  return lineOption({
    labels: trend.map((item) => item.month.slice(2)),
    series: [
      {
        name: '毛利率',
        data: trend.map((item) => (item.gross_margin === null ? null : item.gross_margin * 100)),
        color: '#1f5fbf'
      },
      {
        name: '成本覆盖率',
        data: trend.map((item) => (item.cost_coverage === null ? null : item.cost_coverage * 100)),
        color: '#B45309'
      }
    ],
    percent: true
  })
})

const costOption = computed(() => {
  const brands = data.value?.cost_by_brand || []
  return barOption({
    labels: brands.map((item) => item.brand_name),
    series: [
      { name: '食材成本', data: brands.map((item) => item.food_cost || 0), color: '#B45309' },
      { name: '包装费', data: brands.map((item) => item.pack_cost || 0), color: '#0F766E' },
      { name: '平台佣金', data: brands.map((item) => item.commission || 0), color: '#1f5fbf' },
      { name: '商家配送费', data: brands.map((item) => item.ship_fee || 0), color: '#7C3AED' }
    ],
    stacked: true,
    money: true
  })
})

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
      <div class="grid g4">
        <KpiCard v-for="item in data.kpi.slice(0, 4)" :key="item.label" :kpi="item" />
      </div>
      <div class="grid g4 mt12">
        <KpiCard v-for="item in data.kpi.slice(4)" :key="item.label" :kpi="item" />
      </div>

      <div v-if="!canCost" class="notice notice-warn mt12">
        <div>
          <b>权限提示</b>：当前角色（{{ data.meta.role.name }}）无成本与费用查看权限，
          净销售额、毛利率、贡献率显示为“无权限”。切换右上角角色到“集团管理层/财务”可查看。
        </div>
      </div>

      <div class="grid g23 mt12">
        <PanelCard title="平台对比" hint="佣金与配送费取结算明细，缺失标记“待补”" page="delivery" section="platforms" import-template="delivery_settle">
          <DataTable :columns="platformColumns" :rows="data.platforms" :max-height="260" />
        </PanelCard>
        <PanelCard title="毛利率与覆盖率趋势（近 6 个月）" hint="毛利率按覆盖订单口径重算" page="delivery" section="margin_trend" import-template="delivery_cost">
          <BaseChart :option="marginOption" :height="240" />
        </PanelCard>
      </div>

      <div class="grid g2 mt12">
        <PanelCard title="成本构成（按品牌）" hint="元 · 食材＋包装＋佣金＋配送费" page="delivery" section="cost_by_brand" import-template="delivery_cost">
          <template #actions>
            <el-button size="small" @click="openDetail('delivery_cost', '外卖成本与费用明细')">成本明细</el-button>
          </template>
          <BaseChart :option="costOption" :height="250" :empty="!data.cost_by_brand.length" />
        </PanelCard>

        <PanelCard title="门店外卖表现" hint="未开通显示“不适用”，缺成本显示“待补”" page="delivery" section="stores" import-template="delivery_cost">
          <template #actions>
            <el-button size="small" @click="openDetail('delivery_order', '外卖订单 / 平台明细')">订单明细</el-button>
          </template>
          <DataTable :columns="storeColumns" :rows="data.stores" :max-height="320" />
        </PanelCard>
      </div>

      <div class="notice notice-info mt12">
        <div>
          <b>成本口径</b>：净销售额＝外卖营业额－商家优惠－退款＋商家应得补贴；毛利额＝净销售额－食材成本－包装费；
          贡献额再扣平台佣金与商家承担配送费。成本与费用口径<b>待财务确认</b>，
          当前毛利率分子分母仅包含已取得成本的订单，覆盖率 {{ fmtPercent(data.status_flags.cost_coverage) }}。
        </div>
      </div>
    </template>

    <DetailDrawer v-model="drawerVisible" :detail-type="drawerType" :title="drawerTitle" />
  </div>
</template>
