<script setup lang="ts">
/** KPI 卡片：数值 + 同环比 + 口径备注 + 状态角标。 */
import { computed } from 'vue'
import type { Kpi } from '@/types'
import { fmtDelta, fmtKpi, statusClass, statusText } from '@/utils/format'

const props = defineProps<{ kpi: Kpi }>()

const value = computed(() => fmtKpi(props.kpi.value, props.kpi.unit))
const yoy = computed(() => fmtDelta(props.kpi.yoy, props.kpi.is_pp))
const mom = computed(() => fmtDelta(props.kpi.mom, props.kpi.is_pp))
// 无同比/环比数据时整项不渲染，避免出现一排“— / —”占位；两种情况各自判断
const hasYoy = computed(() => props.kpi.yoy !== null && props.kpi.yoy !== undefined)
const hasMom = computed(() => props.kpi.mom !== null && props.kpi.mom !== undefined)
const showStatus = computed(() => !!props.kpi.status)
</script>

<template>
  <div class="kpi">
    <span v-if="showStatus" class="status kpi-tag" :class="statusClass(props.kpi.status)">
      {{ statusText(props.kpi.status) }}
    </span>
    <div class="kpi-label">{{ props.kpi.label }}</div>
    <div class="kpi-value">
      {{ value.text }}<small v-if="value.unit">{{ value.unit }}</small>
    </div>
    <div class="kpi-meta">
      <span v-if="hasYoy">同比 <b class="dlat" :class="yoy.cls">{{ yoy.text }}</b></span>
      <span v-if="hasMom">环比 <b class="dlat" :class="mom.cls">{{ mom.text }}</b></span>
      <span v-if="props.kpi.note">{{ props.kpi.note }}</span>
    </div>
  </div>
</template>
