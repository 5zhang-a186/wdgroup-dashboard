<script setup lang="ts">
/**
 * 菜品与套餐。
 * 重点：商品/套餐排行、畅销滞销识别、拉蒂娜豪华套餐调价前后对比。
 *
 * 口径提示：占比（share）的分母是全店商品销售额，筛选某个品类后占比不会放大到 100%，
 * 这样才能看出该品类对全店的贡献；排名是“筛选后的结果内再编号”，用于看某品类内部 Top N。
 * 调价前后对比用的是“折算后单价 = 金额 / 数量”，不是标价，避免把赠品/折扣混入单价比较。
 */
import { computed, ref } from 'vue'
import { api } from '@/api'
import { usePageData } from '@/composables/usePageData'
import { useFilterStore } from '@/stores/filter'
import { fmtMoney, fmtPercent } from '@/utils/format'
import DataTable, { type TableColumn } from '@/components/DataTable.vue'
import DetailDrawer from '@/components/DetailDrawer.vue'
import KpiCard from '@/components/KpiCard.vue'
import PanelCard from '@/components/PanelCard.vue'
import SectionExportButton from '@/components/SectionExportButton.vue'

const store = useFilterStore()
const { data, loading, error } = usePageData(api.items)

const drawerVisible = ref(false)

/** 分类下拉：从当前返回数据中提取，避免前后端各维护一份 */
const categories = computed(() => {
  const subs = new Set<string>()
  ;(data.value?.rows || []).forEach((row) => subs.add(row.sub_category))
  return Array.from(subs).filter(Boolean)
})

const mealOptions = ['全部', '午市', '晚市']

const rankColumns: TableColumn[] = [
  { key: 'rank', label: '排名', type: 'text', align: 'center', width: 60 },
  { key: 'item_name', label: '商品 / 套餐', minWidth: 200 },
  { key: 'category', label: '品类', width: 90 },
  { key: 'sub_category', label: '档位', width: 90 },
  { key: 'meal_period', label: '餐段', width: 80 },
  { key: 'audience', label: '人群', width: 80 },
  { key: 'price', label: '单价', type: 'money', align: 'right', width: 90 },
  { key: 'qty', label: '销量', type: 'int', align: 'right', width: 90 },
  { key: 'amount', label: '销售额', type: 'money', align: 'right', width: 110 },
  { key: 'share', label: '占比', type: 'percent', align: 'right', width: 80 }
]

/** 畅销/滞销：以销售额中位数为界，结合同比方向（本期无同比则只看规模） */
const quadrants = computed(() => {
  const rows = (data.value?.rows || []).slice()
  if (!rows.length) return { 畅销: [], 滞销: [] as typeof rows }
  const sorted = rows.map((row) => row.amount).sort((a, b) => a - b)
  const median = sorted[Math.floor(sorted.length / 2)]
  const hot = rows.filter((row) => row.amount >= median).slice(0, 5)
  const cold = rows.filter((row) => row.amount < median).slice(0, 5)
  return { 畅销: hot, 滞销: cold }
})

function openDetail() {
  drawerVisible.value = true
}

function changeCategory(value: string) {
  store.category = value === '全部' ? 'ALL' : value
}

function changeMeal(value: string) {
  store.meal = value === '全部' ? 'ALL' : value
}
</script>

<template>
  <div v-loading="loading">
    <div v-if="error" class="notice notice-err">{{ error }}</div>

    <template v-if="data">
      <div class="item-filters">
        <span class="filter-label">分类</span>
        <el-select
          :model-value="store.category === 'ALL' ? '全部' : store.category"
          size="small"
          style="width: 130px"
          @change="changeCategory"
        >
          <el-option label="全部" value="全部" />
          <el-option v-for="item in categories" :key="item" :label="item" :value="item" />
        </el-select>

        <span class="filter-label">餐段</span>
        <el-select
          :model-value="store.meal === 'ALL' ? '全部' : store.meal"
          size="small"
          style="width: 110px"
          @change="changeMeal"
        >
          <el-option v-for="item in mealOptions" :key="item" :label="item" :value="item" />
        </el-select>
        <span class="filter-tip">餐段筛选仅对套餐生效（拉蒂娜分午市/晚市、成人/儿童）</span>
      </div>

      <div class="grid g4">
        <KpiCard v-for="item in data.kpi" :key="item.label" :kpi="item" />
      </div>
      <div class="kpi-export-row">
        <SectionExportButton page="items" section="kpi" label="导出核心指标" />
      </div>

      <div class="grid g23 mt12">
        <PanelCard title="商品 / 套餐排行" hint="按销售额排名" page="items" section="ranking" import-template="sales_patch">
          <template #actions>
            <el-button size="small" @click="openDetail">商品明细</el-button>
          </template>
          <DataTable :columns="rankColumns" :rows="data.rows.slice(0, 15)" :max-height="420" />
        </PanelCard>

        <PanelCard title="畅销 / 滞销识别" hint="以本期销售额中位数为界" page="items" section="quadrant" import-template="sales_patch">
          <div class="quad-block">
            <div class="quad-title">畅销（销售额高于中位数）</div>
            <div v-for="row in quadrants.畅销" :key="row.item_id" class="quad-row">
              <span class="quad-name">{{ row.item_name }}</span>
              <span class="quad-value">{{ fmtMoney(row.amount) }}</span>
            </div>
          </div>
          <div class="quad-block mt10">
            <div class="quad-title">滞销（销售额低于中位数）</div>
            <div v-for="row in quadrants.滞销" :key="row.item_id" class="quad-row">
              <span class="quad-name">{{ row.item_name }}</span>
              <span class="quad-value">{{ fmtMoney(row.amount) }}</span>
            </div>
          </div>
        </PanelCard>
      </div>

      <PanelCard
        v-if="data.price_compare"
        class="mt12"
        title="拉蒂娜豪华套餐 · 调价前后对比"
        :hint="data.price_compare.note"
        page="items"
        section="price_compare"
      >
        <div class="compare-grid">
          <div class="compare-item">
            <div class="compare-label">调价前（{{ data.price_compare.before_period }}）</div>
            <div class="compare-value">{{ fmtMoney(data.price_compare.before_amount) }} 元</div>
            <div class="compare-sub">
              销量 {{ data.price_compare.before_qty }} · 单均 {{ fmtMoney(data.price_compare.before_price) }} 元
            </div>
          </div>
          <div class="compare-item">
            <div class="compare-label">调价后（{{ data.price_compare.after_period }}）</div>
            <div class="compare-value">{{ fmtMoney(data.price_compare.after_amount) }} 元</div>
            <div class="compare-sub">
              销量 {{ data.price_compare.after_qty }} · 单均 {{ fmtMoney(data.price_compare.after_price) }} 元
            </div>
          </div>
          <div class="compare-item">
            <div class="compare-label">变化</div>
            <div class="compare-value" :class="(data.price_compare.amount_change || 0) >= 0 ? 'up' : 'down'">
              {{ fmtPercent(data.price_compare.amount_change) }}
            </div>
            <div class="compare-sub">销量变化 {{ fmtPercent(data.price_compare.qty_change) }}</div>
          </div>
        </div>
      </PanelCard>
    </template>

    <DetailDrawer v-model="drawerVisible" detail-type="item_sales" title="商品销售明细" />
  </div>
</template>

<style scoped>
.item-filters {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.filter-label {
  font-size: 11px;
  color: #9099a8;
}

.filter-tip {
  font-size: 11px;
  color: var(--muted-2);
}

.quad-block {
  border: 1px solid var(--line-2);
  border-radius: 9px;
  padding: 9px 11px;
}

.quad-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 6px;
  color: var(--ink);
}

.quad-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 11.5px;
  padding: 2px 0;
}

.quad-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quad-value {
  color: var(--ink-2);
  white-space: nowrap;
}

.compare-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.compare-item {
  border: 1px solid var(--line-2);
  border-radius: 9px;
  padding: 9px 11px;
  background: #fcfdff;
}

.compare-label {
  font-size: 11px;
  color: var(--muted);
}

.compare-value {
  font-size: 17px;
  font-weight: 650;
  margin: 3px 0;
}

.compare-sub {
  font-size: 11px;
  color: var(--muted-2);
}
</style>
