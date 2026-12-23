<script setup lang="ts">
/**
 * 卡片外壳：统一标题、右侧操作区与提示文案。
 *
 * 传入 page + section 时，标题右侧自动出现「导出」按钮，只导出这一板块的数据
 * （对应后端 /exports/section）。
 * 传入 importTemplate 时，标题右侧出现「导入」按钮，点击即可把人工数据导入到
 * 这张卡片对应的数据表（对应后端 /imports/*），导入成功后当前页自动刷新。
 */
import SectionExportButton from '@/components/SectionExportButton.vue'
import SectionImportButton from '@/components/SectionImportButton.vue'

defineProps<{
  title: string
  hint?: string
  page?: string         // 所属页面（与后端 export_service 的 page 一致）
  section?: string      // 版块 key；不传则不显示版块导出按钮
  sensitive?: boolean   // 敏感版块（重点账户明细）需填审批单号
  importTemplate?: string // 该卡片对应的导入模板 code；不传则不显示导入按钮
}>()
</script>

<template>
  <section class="panel">
    <div class="panel-head">
      <h3>{{ title }}</h3>
      <span v-if="hint" class="hint">{{ hint }}</span>
      <div class="right">
        <slot name="actions" />
        <SectionImportButton v-if="importTemplate" :template-code="importTemplate" />
        <SectionExportButton
          v-if="page && section"
          :page="page"
          :section="section"
          :sensitive="sensitive"
        />
      </div>
    </div>
    <slot />
  </section>
</template>
