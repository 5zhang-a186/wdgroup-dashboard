<script setup lang="ts">
/** 状态标签：把后端的五类状态渲染成统一配色。 */
import { computed } from 'vue'
import { statusClass, statusText } from '@/utils/format'

const props = defineProps<{ status: string }>()
const cls = computed(() => statusClass(props.status))
const text = computed(() => statusText(props.status))
</script>

<template>
  <span class="status" :class="cls">{{ text }}</span>
</template>
