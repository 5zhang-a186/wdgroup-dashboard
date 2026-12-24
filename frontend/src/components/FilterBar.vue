<script setup lang="ts">
/**
 * 全局筛选栏。
 *
 * 规则：
 * - 品牌/区域/门店联动，选择门店后自动回填品牌与区域。
 * - 平台筛选仅在“外卖与毛利 / 营销与口碑”出现，但状态保留，切页不丢。
 * - 权限被收窄时，对应控件禁用并提示，避免误以为可选。
 *
 * 交互细节：品牌/区域变化会清空已选门店（避免出现“品牌=拉蒂娜 且 门店=其他品牌门店”的矛盾组合），
 * 而门店变化会反向回填品牌与区域；所有筛选写入 URL query，刷新/分享后由页面侧 restoreFromQuery 还原。
 * 平台筛选虽然只在部分页面可见，但其值始终保留在 store 中，切页不会丢，也不会影响非外卖页面的取数口径。
 */
import { computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useFilterStore } from '@/stores/filter'

const store = useFilterStore()
const route = useRoute()
const router = useRouter()

const showPlatform = computed(() => ['delivery', 'marketing'].includes(String(route.name)))

const visibleStores = computed(() => store.visibleStores)

/** 是否处于“下钻到具体门店/品牌/区域”的状态：任一维度被收窄即显示“回到集团视角”出口 */
const drilled = computed(() => store.store !== 'ALL' || store.brand !== 'ALL' || store.region !== 'ALL')

/**
 * scope 里未限定的维度，后端约定返回字符串 'ALL'（不是 null/""），所以判断必须用 isScopeLimited。
 * 早期写成 `!!scope.brand` 会把所有角色的品牌/区域/门店都判成“锁定”，导致三个下拉全部禁用——本次修复的就是这个。
 */
function isScopeLimited(value: string | null | undefined): boolean {
  return !!value && value !== 'ALL'
}

/** 权限锁定判断：只锁定角色本身被限定的维度，未限定的维度始终可选 */
const lockedBrand = computed(() => isScopeLimited(store.dict?.scope?.brand))
const lockedRegion = computed(() => isScopeLimited(store.dict?.scope?.region))
const lockedStore = computed(() => isScopeLimited(store.dict?.scope?.store))

/** 权限锁定的维度给出原因提示，避免用户以为是坏了（未限定时返回空串，不渲染提示） */
const lockedHint = computed(() => {
  const scope = store.dict?.scope
  if (!scope) return ''
  const parts: string[] = []
  if (isScopeLimited(scope.brand)) parts.push('品牌')
  if (isScopeLimited(scope.region)) parts.push('区域')
  if (isScopeLimited(scope.store)) parts.push('门店')
  return parts.length ? `当前角色仅可选权限内的${parts.join('/')}` : ''
})

/**
 * 品牌变化：保留区域，若已选门店不属于新品牌则清回“全部门店”。
 * 不能无条件清空门店：用户先选门店、后回头改品牌是很常见的操作，无条件清掉会让人以为“门店选不了”。
 */
function onBrandChange() {
  if (store.store === 'ALL') return
  const target = store.dict?.stores.find((s) => s.id === store.store)
  if (target && store.brand !== 'ALL' && target.brand_id !== store.brand) store.store = 'ALL'
}

/** 区域变化：同上，只在不匹配时清门店 */
function onRegionChange() {
  if (store.store === 'ALL') return
  const target = store.dict?.stores.find((s) => s.id === store.store)
  if (target && store.region !== 'ALL' && target.region_id !== store.region) store.store = 'ALL'
}

/** 门店变化：回填品牌与区域，保证筛选一致 */
function onStoreChange(value: string) {
  if (!value || value === 'ALL') return
  const target = store.dict?.stores.find((s) => s.id === value)
  if (target) {
    store.brand = target.brand_id
    store.region = target.region_id
  }
}

function reset() {
  store.reset()
  ElMessage.success('筛选已重置')
}

/**
 * 从下钻状态回到集团视角。
 *
 * 为什么单独给按钮：点击首页“门店实收排行”某一行的下钻实现是把 store/brand/region 一并改写，
 * 结果筛选栏三个下拉同时被锁成“某品牌 · 某区域 · 某门店”，页面上除了逐个手动改回去没有别的出路，
 * 用户会以为“点进去就回不来了”。这里给一个显式出口，且尊重权限：受限角色只能回到自己被允许的范围
 * （由 store.backToGroup 按 scope 回写，不会越权）。
 */
function backToGroup() {
  store.backToGroup()
}

// 筛选变化写入 URL，便于分享与刷新复现
watch(
  () => [store.period, store.start, store.end, store.brand, store.region, store.store, store.platform],
  () => {
    const query: Record<string, string> = {}
    Object.entries(store.toQuery()).forEach(([key, value]) => {
      if (value) query[key] = String(value)
    })
    router.replace({ query })
  }
)
</script>

<template>
  <div class="filter-bar">
    <el-select v-model="store.period" size="small" style="width: 120px" placeholder="期间">
      <el-option
        v-for="period in store.dict?.periods || []"
        :key="period.id"
        :label="period.name"
        :value="period.id"
      />
    </el-select>

    <template v-if="store.period === 'custom'">
      <el-date-picker
        v-model="store.start"
        type="date"
        size="small"
        value-format="YYYY-MM-DD"
        placeholder="开始日期"
        style="width: 140px"
      />
      <span class="tilde">至</span>
      <el-date-picker
        v-model="store.end"
        type="date"
        size="small"
        value-format="YYYY-MM-DD"
        placeholder="结束日期"
        style="width: 140px"
      />
    </template>

    <span class="label">品牌</span>
    <el-select v-model="store.brand" size="small" style="width: 130px" :disabled="lockedBrand" :title="lockedHint" @change="onBrandChange">
      <el-option label="全部品牌" value="ALL" />
      <el-option
        v-for="brand in store.dict?.brands || []"
        :key="brand.id"
        :label="brand.name"
        :value="brand.id"
      />
    </el-select>

    <span class="label">区域</span>
    <el-select v-model="store.region" size="small" style="width: 120px" :disabled="lockedRegion" :title="lockedHint" @change="onRegionChange">
      <el-option label="全部区域" value="ALL" />
      <el-option
        v-for="region in store.dict?.regions || []"
        :key="region.id"
        :label="region.name"
        :value="region.id"
      />
    </el-select>

    <span class="label">门店</span>
    <el-select
      v-model="store.store"
      size="small"
      style="width: 210px"
      :filterable="!lockedStore"
      :disabled="lockedStore"
      :title="lockedHint"
      @change="onStoreChange"
    >
      <el-option :label="`全部门店（${visibleStores.length}）`" value="ALL" />
      <el-option
        v-for="item in visibleStores"
        :key="item.id"
        :label="item.status === 'closed' ? `${item.name}（已闭店）` : item.name"
        :value="item.id"
      />
    </el-select>

    <template v-if="showPlatform">
      <span class="label">平台</span>
      <el-select v-model="store.platform" size="small" style="width: 130px">
        <el-option label="全部平台" value="ALL" />
        <el-option
          v-for="platform in store.dict?.platforms || []"
          :key="platform.id"
          :label="platform.name"
          :value="platform.id"
        />
      </el-select>
    </template>

    <el-button v-if="drilled" size="small" type="primary" plain @click="backToGroup">回到集团视角</el-button>
    <el-button size="small" @click="reset">重置筛选</el-button>
    <span v-if="store.dict?.scope?.restricted" class="restricted" :title="lockedHint">
      当前角色数据范围受限：{{ store.dict?.scope?.store_count }} 家门店
      <template v-if="lockedHint">（{{ lockedHint }}）</template>
    </span>
  </div>
</template>

<style scoped>
.filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 20px;
  background: #fbfcfe;
  border-bottom: 1px solid var(--line);
  position: sticky;
  top: 108px;
  z-index: 38;
}

.filter-bar .label {
  font-size: 11px;
  color: #9099a8;
}

.tilde {
  font-size: 11px;
  color: var(--muted);
}

.restricted {
  font-size: 11px;
  color: var(--warn);
  background: var(--warn-bg);
  border: 1px solid #f3d9a4;
  border-radius: 5px;
  padding: 1px 7px;
}
</style>
