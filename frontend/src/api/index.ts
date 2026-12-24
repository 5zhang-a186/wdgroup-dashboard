import { http, unwrap } from './client'
import type {
  AiResult,
  DeliveryData,
  DetailData,
  FilterDict,
  ImportBatch,
  ImportPreview,
  ImportSubmitResult,
  ItemsData,
  MembersData,
  OverviewData,
  ReviewsData,
  SalesData
} from '@/types'

/**
 * 各业务接口的薄封装，保持一处定义、各处复用。
 *
 * 约定：这里只做 URL 与返回类型的映射，不做任何参数拼装或数据加工；
 * 所有方法都经 unwrap 拆包，因此调用方拿到的直接是 data 本体（类型见 @/types）。
 * 筛选参数统一由 store.params 提供（含 period/brand/region/store/platform/category/meal），
 * 新增接口时沿用同一套参数，避免出现“某个页面筛选不生效”的遗漏。
 */

export const api = {
  /** 筛选字典与权限能力位 */
  dict: () => unwrap<FilterDict>(http.get('/filters')),

  /** 指标字典（口径说明） */
  metrics: () =>
    unwrap<Array<Record<string, any>>>(http.get('/metrics')),

  /** 首页经营总览 */
  overview: (params: Record<string, any>) =>
    unwrap<OverviewData>(http.get('/overview', { params })),

  /** 经营与折扣 */
  sales: (params: Record<string, any>) =>
    unwrap<SalesData>(http.get('/sales', { params })),

  /** 菜品与套餐 */
  items: (params: Record<string, any>) =>
    unwrap<ItemsData>(http.get('/items', { params })),

  /** 会员 */
  members: (params: Record<string, any>) =>
    unwrap<MembersData>(http.get('/members', { params })),

  /** 外卖与毛利 */
  delivery: (params: Record<string, any>) =>
    unwrap<DeliveryData>(http.get('/delivery', { params })),

  /** 营销与口碑 */
  reviews: (params: Record<string, any>) =>
    unwrap<ReviewsData>(http.get('/reviews', { params })),

  /** 明细查询 */
  detail: (type: string, params: Record<string, any>) =>
    unwrap<DetailData>(http.get(`/details/${type}`, { params })),

  /** 页面汇总导出地址（由浏览器直接下载） */
  exportUrl: (page: string, params: Record<string, any>, format = 'csv') => {
    const search = new URLSearchParams({ ...params, page, file_format: format })
    return `/api/v1/exports/page?${search.toString()}`
  },

  /** 某页面可单独导出的版块清单 */
  sections: (page: string) =>
    unwrap<Array<{ key: string; name: string }>>(http.get('/exports/sections', { params: { page } })),

  /** 版块级导出地址（只导出页面里的某一张表/卡片） */
  exportSectionUrl: (
    page: string,
    section: string,
    params: Record<string, any>,
    format = 'csv',
    approvalNo = ''
  ) => {
    const search = new URLSearchParams({
      ...params,
      page,
      section,
      file_format: format,
      ...(approvalNo ? { approval_no: approvalNo } : {})
    })
    return `/api/v1/exports/section?${search.toString()}`
  },

  /** 导入模板清单 */
  importTemplates: () =>
    unwrap<Array<{
      code: string
      name: string
      description: string
      columns: Array<{ key: string; required: boolean; kind: string }>
      sample: Array<Record<string, string>>
    }>>(http.get('/imports/templates')),

  /** 下载导入模板 CSV */
  /** 模板下载地址；format 可选 csv（默认）或 xlsx */
  importTemplateUrl: (code: string, format: 'csv' | 'xlsx' = 'csv') =>
    `/api/v1/imports/templates/${code}/file?format=${format}`,

  /** 导入校验预览（不落库） */
  importPreview: (templateCode: string, file: File) => {
    const form = new FormData()
    form.append('template_code', templateCode)
    form.append('file', file)
    return unwrap<ImportPreview>(http.post('/imports/preview', form))
  },

  /** 提交导入（落库） */
  importSubmit: (templateCode: string, file: File) => {
    const form = new FormData()
    form.append('template_code', templateCode)
    form.append('file', file)
    return unwrap<ImportSubmitResult>(http.post('/imports/submit', form))
  },

  /** 最近导入批次 */
  importBatches: () => unwrap<Array<ImportBatch>>(http.get('/imports/batches')),

  /** 清空全部事实数据（保留维表与账号），用于导入前后对比 */
  importClear: () => unwrap<{ deleted: Record<string, number>; total: number }>(
    http.post('/imports/clear')
  ),

  /** AI 问数 */
  ask: (question: string, params: Record<string, any>) =>
    unwrap<AiResult>(http.post('/ai/ask', { question }, { params })),

  /** 生成月报 */
  report: (params: Record<string, any>) =>
    unwrap<{ markdown: string; title: string; period: string; reference: string }>(
      http.post('/ai/report', {}, { params })
    )
}
