<script setup lang="ts">
/**
 * 版块导出按钮：放在每张 PanelCard 标题右侧，只导出当前这一张表/卡片。
 *
 * 为什么不做成按钮组下拉：用户反馈“我只想要这个版块的数据”，所以直接在卡片上给出入口，
 * 不用先找到顶部“导出整页”。
 *
 * 导出地址由 api.exportSectionUrl 拼装，带上当前筛选条件（期间/品牌/区域/门店/平台/品类），
 * 保证导出的行与页面当前显示的行完全一致。
 * 重点账户等敏感版块由后端校验权限并要求审批单号，这里只负责把服务端错误提示出来。
 */
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '@/api'
import { useFilterStore } from '@/stores/filter'

const props = defineProps<{
  page: string        // 所属页面
  section: string     // 版块 key（与后端 export_service.SECTIONS 一致）
  label?: string      // 按钮文字，默认“导出”
  sensitive?: boolean // 是否为敏感版块（需审批单号）
  formats?: string[]  // 可导出的格式，默认仅 csv
}>()

const store = useFilterStore()

/** 执行导出：带当前筛选条件直接下载文件。 */
async function handleExport() {
  let approvalNo = ''
  if (props.sensitive) {
    try {
      const result = await ElMessageBox.prompt(
        '该版块包含脱敏后的会员 ID 明细，导出需填写审批单号备查：',
        '导出敏感数据',
        { inputPattern: /\S+/, inputErrorMessage: '请填写审批单号' }
      )
      approvalNo = result.value
    } catch {
      return
    }
  }
  const url = api.exportSectionUrl(props.page, props.section, store.params, 'csv', approvalNo)
  try {
    const response = await fetch(url, {
      headers: { 'X-Role': store.role }
    })
    if (!response.ok) {
      let detail = `导出失败（${response.status}）`
      try {
        const body = await response.json()
        detail = body.detail || detail
      } catch {
        /* 忽略非 JSON 错误体 */
      }
      ElMessage.error(detail)
      return
    }
    const blob = await response.blob()
    // 文件名从 Content-Disposition 的 filename* 中解析，回退为默认名
    const disposition = response.headers.get('Content-Disposition') || ''
    const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
    const fileName = match ? decodeURIComponent(match[1]) : `${props.page}_${props.section}.csv`
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = fileName
    link.click()
    URL.revokeObjectURL(link.href)
    const rows = response.headers.get('X-Export-Rows') || ''
    ElMessage.success(`已导出本版块${rows ? `（${rows} 行）` : ''}`)
  } catch (error: any) {
    ElMessage.error(error?.message || '导出失败')
  }
}
</script>

<template>
  <button class="section-export" type="button" title="只导出这一板块的数据" @click="handleExport">
    <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
      <path
        d="M8 1v9m0 0L4.8 6.8M8 10l3.2-3.2M2 12.5h12"
        fill="none"
        stroke="currentColor"
        stroke-width="1.6"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
    <span>{{ label || '导出' }}</span>
  </button>
</template>

<style scoped>
.section-export {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 9px;
  font-size: 12px;
  color: #5b6472;
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.15s;
}

.section-export:hover {
  color: var(--accent);
  border-color: var(--accent);
  background: var(--accent-soft);
}
</style>
