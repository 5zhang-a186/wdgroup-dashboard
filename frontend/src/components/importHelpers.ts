/**
 * 数据导入的前端公共常量与工具（SectionImportButton 与 ImportView 共用）。
 *
 * 放公共文件是为了避免两处各自维护一份"权限角色 / 类型中文名 / 错误提取"，以后改一处即可。
 */
import type { ImportPreview, ImportSubmitResult } from '@/types'

/** 与后端 import_api.IMPORT_ROLES 保持一致 */
export const IMPORT_ROLES = ['mkt', 'fin', 'admin']

/** 导入模板结构（与后端 /imports/templates 返回一致） */
export type ImportTemplate = {
  code: string
  name: string
  description: string
  // key 是 CSV 表头（中文列名），field 是字段名（预览行数据的键）
  // derived=true 表示该列由系统按 formula 自动计算，文件里可不填
  columns: Array<{
    key: string
    field: string
    required: boolean
    kind: string
    derived?: boolean
    formula?: string
  }>
  sample: Array<Record<string, string>>
}

/** 列类型代码转中文说明，便于用户看懂模板表头 */
export const KIND_LABEL: Record<string, string> = {
  str: '文本',
  date: '日期（YYYY-MM-DD）',
  month: '月份（YYYY-MM）',
  int: '整数',
  float: '数值'
}

/**
 * 导入模板 → 导入后会影响哪些指标/版块（按上一轮实测整理）。
 * 放在弹窗里=“导入后哪片数据会变”，回应用户“不知道导入之后哪里会变化”的反馈。
 * 以后若后端计算口径调整，这里也要同步更新，否则提示会失真。
 */
export const IMPORT_EFFECTS: Record<string, string[]> = {
  budget: ['销售页：预算完成率、预算缺口、剩余日均目标、门店预算达成'],
  sales_patch: [
    '总览：实收、客流、四品牌对比、门店排行',
    '销售页：实收/流水趋势、客流、折扣结构、门店同比环比'
  ],
  item_sales: [
    '菜品页：商品/套餐排行、畅销/滞销识别、套餐销售额占比、核心指标（销售额/销量/在售 SKU）'
  ],
  member_daily: [
    '会员页：新增会员/活跃会员/复购会员/会员消费金额/储值金额 KPI、新增会员趋势（近 12 个月）'
  ],
  member_level: ['会员页：会员等级结构占比图'],
  member_key_account: ['会员页：重点账户数、合计消费、占会员消费、重点账户明细'],
  wechat: ['营销页：公众号净增（近 6 个月）趋势'],
  delivery_cost: ['外卖页：毛利率、成本覆盖率、成本构成、门店外卖表现'],
  delivery_settle: ['外卖页：平台对比、扣费后贡献率、平台佣金/配送费'],
  review: ['营销页：评分分项、差评主题分布、门店口碑（点评快照按月份生效，导入哪个月就切到那个期间查看）']
}

/** 从后端错误体中提取可读提示（统一 {detail} 与 axios 包装两种情况） */
export function extractImportError(error: any): string {
  const data = error?.response?.data || error?.data || error
  if (typeof data?.detail === 'string') return data.detail
  if (typeof data?.message === 'string' && data.message !== 'ok') return data.message
  return error?.message || '操作失败'
}

/** 导入预览/提交结果的通用类型再导出，方便组件引用 */
export type { ImportPreview, ImportSubmitResult }
