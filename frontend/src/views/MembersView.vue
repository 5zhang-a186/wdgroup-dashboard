<script setup lang="ts">
/**
 * 会员。
 * 重点：新增/活跃/复购、等级结构、重点账户消费占比（明细默认脱敏且限权）。
 *
 * 口径提示：新增/活跃/复购为门店日表逐日相加的“人次”口径，跨天不去重，
 * 因此只适合看趋势与量级，不能当作区间唯一会员数引用；储值净流入 = 储值 − 退款，由展示层相减得到。
 * 重点账户模块只展示脱敏 ID，查看可识别身份明细需要 canViewMemberDetail 能力位，无权限时展示“无权限”状态而非空表。
 */
import { computed, ref } from 'vue'
import { api } from '@/api'
import { usePageData } from '@/composables/usePageData'
import { useFilterStore } from '@/stores/filter'
import { barOption, hBarOption } from '@/utils/charts'
import { fmtInt, fmtMoney, fmtPercent } from '@/utils/format'
import BaseChart from '@/components/BaseChart.vue'
import DataTable, { type TableColumn } from '@/components/DataTable.vue'
import DetailDrawer from '@/components/DetailDrawer.vue'
import KpiCard from '@/components/KpiCard.vue'
import PanelCard from '@/components/PanelCard.vue'
import SectionExportButton from '@/components/SectionExportButton.vue'

const store = useFilterStore()
const { data, loading, error } = usePageData(api.members)

const drawerVisible = ref(false)
const drawerType = ref('member_daily')
const drawerTitle = ref('会员消费明细')

const trendOption = computed(() =>
  barOption({
    labels: (data.value?.trend || []).map((item) => item.month.slice(2)),
    series: [
      { name: '新增会员', data: (data.value?.trend || []).map((item) => item.new_members), color: '#1f5fbf' }
    ]
  })
)

const levelOption = computed(() =>
  hBarOption({
    labels: (data.value?.levels || []).map((item) => item.level),
    values: (data.value?.levels || []).map((item) => item.amount),
    color: '#1f5fbf'
  })
)

const keyColumns: TableColumn[] = [
  { key: 'member_id', label: '会员（脱敏 ID）', minWidth: 130 },
  { key: 'store_name', label: '门店', minWidth: 160 },
  { key: 'visits', label: '消费次数', type: 'int', align: 'right', width: 100 },
  { key: 'amount', label: '消费金额', type: 'money', align: 'right', width: 120 },
  { key: 'set_qty', label: '套餐数量', type: 'int', align: 'right', width: 100 }
]

function openKeyAccounts() {
  drawerType.value = 'key_account'
  drawerTitle.value = '重点账户明细（脱敏）'
  drawerVisible.value = true
}

function openMemberDaily() {
  drawerType.value = 'member_daily'
  drawerTitle.value = '会员消费明细'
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
        <SectionExportButton page="members" section="kpi" label="导出核心指标" />
      </div>

      <div class="grid g23 mt12">
        <PanelCard title="新增会员趋势（近 12 个月）" hint="人 · 支持月度同比" page="members" section="trend" import-template="member_daily">
          <BaseChart :option="trendOption" :height="232" />
        </PanelCard>
        <PanelCard title="会员等级结构" hint="按等级消费金额占比" page="members" section="levels" import-template="member_level">
          <BaseChart :option="levelOption" :height="200" :empty="!data.levels.length" />
        </PanelCard>
      </div>

      <PanelCard
        class="mt12"
        title="重点账户"
        hint="疑似黄牛账户：按月维护名单、按会员 ID 去重，默认脱敏"
        page="members"
        section="key_accounts"
        :sensitive="true"
        import-template="member_key_account"
      >
        <template #actions>
          <el-tooltip content="重点账户指被市场部登记为疑似“黄牛/代购”的会员（高频套利、批量囤券），按月维护名单；页面默认脱敏展示，明细需单独授权。" placement="top" :show-after="200">
            <span class="key-help">什么是黄牛？</span>
          </el-tooltip>
          <el-button size="small" @click="openKeyAccounts">重点账户明细</el-button>
          <el-button size="small" @click="openMemberDaily">会员消费明细</el-button>
        </template>

        <div class="key-summary">
          <div class="key-item">
            <div class="key-label">重点账户数</div>
            <div class="key-value">{{ data.key_accounts.count }} 个</div>
          </div>
          <div class="key-item">
            <div class="key-label">合计消费</div>
            <div class="key-value">{{ fmtMoney(data.key_accounts.total) }}</div>
          </div>
          <div class="key-item">
            <div class="key-label">占会员消费</div>
            <div class="key-value">{{ fmtPercent(data.key_accounts.share) }}</div>
          </div>
        </div>

        <DataTable
          v-if="data.key_accounts.detail_visible"
          class="mt12"
          :columns="keyColumns"
          :rows="data.key_accounts.rows"
          :max-height="260"
        />
        <div v-else class="notice notice-warn mt12">
          <div>
            <b>权限提示</b>：当前角色（{{ data.meta.role.name }}）仅可查看重点账户汇总占比，
            明细需申请授权。切换右上角角色到“市场部”可查看脱敏明细。
          </div>
        </div>
      </PanelCard>
    </template>

    <DetailDrawer v-model="drawerVisible" :detail-type="drawerType" :title="drawerTitle" />
  </div>
</template>

<style scoped>
.key-summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.key-item {
  border: 1px solid var(--line-2);
  border-radius: 9px;
  padding: 8px 11px;
  background: #fcfdff;
}

.key-label {
  font-size: 11px;
  color: var(--muted);
}

.key-value {
  font-size: 15px;
  font-weight: 600;
  margin-top: 2px;
}

.key-help {
  font-size: 11px;
  color: var(--accent);
  border-bottom: 1px dashed var(--accent);
  cursor: help;
  margin-right: 2px;
  white-space: nowrap;
}
</style>
