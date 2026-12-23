<script setup lang="ts">
/**
 * 应用外壳：顶部栏 + 筛选 + 路由内容 + 全局面板。
 *
 * 职责边界：
 * - 只负责布局、全局筛选、角色切换、导出与 AI 入口；
 * - 具体指标一律由各页面通过接口获取，不在此处计算。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '@/api'
import { useFilterStore } from '@/stores/filter'
import FilterBar from '@/components/FilterBar.vue'
import AiPanel from '@/components/AiPanel.vue'

const store = useFilterStore()
const route = useRoute()
const router = useRouter()

const aiVisible = ref(false)
const metricsVisible = ref(false)
const metrics = ref<Array<Record<string, any>>>([])
const metricsLoading = ref(false)

/** 演示角色：与后端种子账号对应 */
const roles = [
  { id: 'exec', name: '集团管理层' },
  { id: 'mkt', name: '市场部' },
  { id: 'brand', name: '品牌负责人（拉蒂娜）' },
  { id: 'region', name: '区域负责人（华东）' },
  { id: 'store', name: '门店店长（新六百店）' },
  { id: 'fin', name: '财务' }
]

const crumbs = computed(() => {
  const items: Array<{ label: string; action?: string }> = [{ label: '集团', action: 'root' }]
  if (store.brand !== 'ALL') {
    const brand = store.dict?.brands.find((b) => b.id === store.brand)
    if (brand) items.push({ label: brand.name })
  }
  if (store.store !== 'ALL') {
    const target = store.dict?.stores.find((s) => s.id === store.store)
    if (target) items.push({ label: target.name })
  }
  return items
})

const pageTitle = computed(() => (route.meta.title as string) || '')

/** 顶部导航菜单定义（顺序即展示顺序） */
const navItems = [
  { path: '/overview', label: '首页经营总览' },
  { path: '/sales', label: '经营与折扣' },
  { path: '/items', label: '菜品与套餐' },
  { path: '/members', label: '会员' },
  { path: '/delivery', label: '外卖与毛利' },
  { path: '/marketing', label: '营销与口碑' },
  // 导入入口改到各版块卡片标题右侧的「导入」按钮；顶部保留「导入记录」菜单，
  // 用于回溯每次导入的批次号/操作人/成功失败行数与错误明细（集中导入也在此页）。
  { path: '/import', label: '导入记录' }
]

/** 当前激活的导航路径（hash 路由下 route.path 即为激活页） */
const activeNav = computed(() => route.path)

const scopeText = computed(() => {
  const dict = store.dict
  if (!dict) return ''
  const brand = store.brand === 'ALL' ? '全部品牌' : dict.brands.find((b) => b.id === store.brand)?.name || store.brand
  const region = store.region === 'ALL' ? '全部区域' : dict.regions.find((r) => r.id === store.region)?.name || store.region
  const target = dict.stores.find((s) => s.id === store.store)
  const storeLabel = store.store === 'ALL' ? '全部门店' : target?.name || store.store
  return `${brand} · ${region} · ${storeLabel}`
})

async function onRoleChange(role: string) {
  await store.switchRole(role)
  ElMessage.success(`角色已切换：${roles.find((r) => r.id === role)?.name || role}`)
}

function backToGroup() {
  store.backToGroup()
}

/** 页面汇总导出：直接由浏览器下载，服务端写审计 */
function exportPage() {
  const page = String(route.name || 'overview')
  window.open(api.exportUrl(page, store.params, 'csv'), '_blank')
  ElMessage.success('已开始导出当前页面汇总（随筛选与角色变化）')
}

async function openMetrics() {
  metricsVisible.value = true
  if (metrics.value.length) return
  metricsLoading.value = true
  try {
    metrics.value = await api.metrics()
  } finally {
    metricsLoading.value = false
  }
}

onMounted(async () => {
  const query = route.query as Record<string, string>
  if (Object.keys(query).length) store.restoreFromQuery(query)
  await store.loadDict()
})

// 路由切换时把筛选写回 URL，保证分享链接可复现
watch(
  () => route.fullPath,
  () => {
    if (!store.dict) return
    const query: Record<string, string> = {}
    Object.entries(store.toQuery()).forEach(([key, value]) => {
      if (value) query[key] = String(value)
    })
    const current = JSON.stringify(route.query)
    if (current !== JSON.stringify(query)) router.replace({ query })
  }
)
</script>

<template>
  <header class="app-header">
    <div class="logo">WD</div>
    <div class="headline">
      <h1>集团市场部运营数据看板</h1>
      <p class="sub">
        <span class="demo-badge">演示数据</span>
        数据截至 {{ store.dict?.data_cutoff || '—' }} · 指标口径版本 v1.0 · 覆盖全部品牌与门店（含已闭店）
      </p>
    </div>
    <div class="header-actions">
      <span class="role-label">角色</span>
      <el-select
        :model-value="store.role"
        class="role-select"
        size="small"
        @change="onRoleChange"
      >
        <el-option v-for="role in roles" :key="role.id" :label="role.name" :value="role.id" />
      </el-select>
      <el-button size="small" @click="openMetrics">口径说明</el-button>
      <el-button size="small" @click="exportPage">导出</el-button>
      <el-button size="small" type="primary" @click="aiVisible = true">AI 问数</el-button>
    </div>
  </header>

  <nav class="tabs">
    <router-link
      v-for="item in navItems"
      :key="item.path"
      :to="item.path"
      class="tab-item"
      :class="{ active: activeNav === item.path }"
    >
      {{ item.label }}
    </router-link>
  </nav>

  <FilterBar />

  <main class="page">
    <div class="crumb-bar">
      <div class="crumbs">
        <template v-for="(item, index) in crumbs" :key="item.label">
          <span v-if="index">›</span>
          <b v-if="index === crumbs.length - 1">{{ item.label }}</b>
          <a v-else @click="backToGroup">{{ item.label }}</a>
        </template>
        <a v-if="crumbs.length > 1" style="margin-left: 6px" @click="backToGroup">回到集团</a>
      </div>
      <div class="scope-chip">
        {{ pageTitle }} · {{ scopeText }} · {{ store.lastMeta?.scope?.store_count ?? store.dict?.scope?.store_count ?? 0 }} 家门店
      </div>
    </div>

    <router-view v-slot="{ Component }">
      <component :is="Component" />
    </router-view>

    <footer class="page-foot">
      演示说明：数据由固定种子生成，用于验证界面、口径与下钻逻辑，不代表真实经营数据。成本与外卖费用口径标注“待财务确认”。
    </footer>
  </main>

  <AiPanel v-model="aiVisible" />

  <el-dialog v-model="metricsVisible" title="指标口径说明" width="1080px">
    <div v-loading="metricsLoading">
      <p class="drawer-note">
        统一规则：集团/品牌/区域比率按各自汇总分子分母重算，不做比率平均；同比仅比较可比门店；
        零分母显示“—”；缺失不补 0；成本与费用口径标注“待财务确认”。
      </p>
      <el-table :data="metrics" size="small" max-height="460">
        <el-table-column prop="metric_code" label="编码" width="70" />
        <el-table-column prop="metric_name" label="指标" width="140" />
        <el-table-column prop="formula" label="公式（分子 ÷ 分母）" min-width="240" />
        <el-table-column prop="source" label="数据来源" min-width="150" />
        <el-table-column prop="refresh" label="更新频率" width="100" />
        <el-table-column prop="missing_rule" label="缺失/待确认规则" min-width="200" />
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <span class="status" :class="row.status === 'confirmed' ? 'status-ok' : 'status-finance'">
              {{ row.status === 'confirmed' ? '已确认' : '待财务确认' }}
            </span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </el-dialog>
</template>

<style scoped>
.role-label {
  font-size: 11px;
  color: var(--muted);
}

.page-foot {
  margin-top: 26px;
  font-size: 10.5px;
  color: #9aa3b2;
  line-height: 1.7;
  border-top: 1px dashed var(--line);
  padding-top: 12px;
}
</style>
