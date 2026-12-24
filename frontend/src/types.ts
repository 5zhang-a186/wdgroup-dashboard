/** 与后端接口一一对应的类型定义。 */

export interface Envelope<T> {
  code: number
  message: string
  data: T
}

export interface DictItem {
  id: string
  name: string
}

export interface StoreItem {
  id: string
  name: string
  brand_id: string
  region_id: string
  status: string
  delivery_enabled: boolean
  open_date: string | null
  close_date: string | null
}

export interface FilterDict {
  brands: Array<DictItem & { name_en: string; color: string }>
  regions: DictItem[]
  stores: StoreItem[]
  platforms: DictItem[]
  periods: DictItem[]
  data_cutoff: string
  role: { id: string; name: string }
  capabilities: {
    view_cost: boolean
    view_member_detail: boolean
    export_detail: boolean
  }
  scope: {
    brand: string
    region: string
    store: string
    store_count: number
    restricted: boolean
  }
}

export interface Meta {
  period: string
  period_label: string
  scope: {
    brand: string
    region: string
    store: string
    store_count: number
    text: string
    restricted: boolean
  }
  metric_version: string
  data_updated_at: string | null
  role: { id: string; name: string }
  capabilities: {
    view_cost: boolean
    view_member_detail: boolean
    export_detail: boolean
  }
}

/** 单个 KPI 卡片。value 为原始值：比率类为小数，金额为元。 */
export interface Kpi {
  label: string
  value: number | null
  unit: string
  yoy: number | null
  mom: number | null
  is_pp: boolean
  note: string
  status: string
}

export interface TrendPoint {
  date: string
  net: number
  gross: number
  guests: number
}

export interface StoreRankRow {
  store_id: string
  store_name: string
  brand_id: string
  brand_name: string
  region_id: string
  region_name: string
  net_amount: number
  gross_amount: number
  discount_amount: number
  guest_count: number
  order_count: number
  ticket: number | null
  disc_rate: number | null
  yoy: number | null
  mom: number | null
  comparable: boolean
  status: string
  rank: number
  budget?: number
  budget_rate?: number | null
}

export interface ExcludedStore {
  store_id: string
  store_name: string
  reason: string
}

export interface FreshnessRow {
  domain: string
  domain_name: string
  latest_biz_date: string | null
  etl_time: string | null
  note: string
}

export interface AnomalyRow {
  date: string
  store_id: string
  store_name: string
  type: string
  level: string
  detail: string
}

export interface OverviewData {
  kpi: Kpi[]
  trend: TrendPoint[]
  brands: Array<{
    brand_id: string
    brand_name: string
    color: string
    net_amount: number
    mom: number | null
    guest_count: number
    ticket: number | null
    delivery_share: number | null
  }>
  ranking: StoreRankRow[]
  comparable: {
    count: number
    excluded_count: number
    excluded: ExcludedStore[]
    prior_period: string
  }
  freshness: FreshnessRow[]
  anomalies: AnomalyRow[]
  status_flags: {
    not_applicable_stores: Array<{ store_id: string; store_name: string }>
    pending_cost_stores: Array<{ store_id: string; store_name: string }>
    pending_settle_stores: Array<{ store_id: string; store_name: string }>
    cost_coverage: number | null
    missing_days: number
  }
  meta: Meta
}

export interface SalesData {
  kpi: Kpi[]
  trend: TrendPoint[]
  budget: {
    budget: number
    elapsed_days: number
    total_days: number
    progress: number | null
    gap: number | null
    remain_days: number
    daily_target: number | null
    completion: number | null
  }
  discount_mix: Array<{ category: string; amount: number; share: number | null }>
  brand_discount_mix: Array<{ brand_id: string; brand_name: string; mix: Record<string, number> }>
  stores: StoreRankRow[]
  comparable: { count: number; excluded: ExcludedStore[] }
  meta: Meta
}

export interface ItemRow {
  item_id: string
  item_name: string
  brand_id: string
  item_type: string
  category: string
  sub_category: string
  meal_period: string
  audience: string
  price: number
  qty: number
  amount: number
  share: number | null
  rank: number
}

export interface ItemsData {
  kpi: Kpi[]
  rows: ItemRow[]
  price_compare: {
    before_period: string
    after_period: string
    before_qty: number
    after_qty: number
    before_amount: number
    after_amount: number
    before_price: number | null
    after_price: number | null
    qty_change: number | null
    amount_change: number | null
    note: string
  } | null
  meta: Meta
}

export interface MembersData {
  kpi: Kpi[]
  levels: Array<{ level: string; amount: number; share: number | null }>
  trend: Array<{ month: string; new_members: number; active_members: number }>
  key_accounts: {
    total: number
    count: number
    share: number | null
    detail_visible: boolean
    rows: Array<{
      member_id: string
      store_id: string
      brand_id: string
      visits: number
      amount: number
      set_qty: number
    }>
  }
  meta: Meta
}

export interface DeliveryData {
  kpi: Kpi[]
  platforms: Array<{
    platform_id: string
    platform_name: string
    revenue: number
    orders: number
    avg_amount: number | null
    commission: number | null
    ship_fee: number | null
    net_sales: number | null
    gross_margin: number | null
    contrib_rate: number | null
    cost_coverage: number | null
  }>
  stores: Array<{
    store_id: string
    store_name: string
    brand_name: string
    revenue: number
    orders: number
    avg_amount: number | null
    revenue_share: number | null
    net_sales: number | null
    gross_margin: number | null
    contrib_rate: number | null
    cost_coverage: number | null
    status: string
  }>
  cost_by_brand: Array<{
    brand_id: string
    brand_name: string
    color: string
    food_cost: number | null
    pack_cost: number | null
    commission: number | null
    ship_fee: number | null
  }>
  margin_trend: Array<{
    month: string
    gross_margin: number | null
    contrib_rate: number | null
    cost_coverage: number | null
  }>
  status_flags: {
    not_applicable_stores: Array<{ store_id: string; store_name: string }>
    pending_cost_stores: Array<{ store_id: string; store_name: string }>
    pending_settle_stores: Array<{ store_id: string; store_name: string }>
    cost_coverage: number | null
    missing_days: number
  }
  meta: Meta
}

export interface ReviewsData {
  kpi: Kpi[]
  review: {
    snapshot_date: string | null
    rating: number | null
    dims: Record<string, number | null>
    bad_rate: number | null
    review_count: number
    bad_count: number
    themes: Array<{ theme: string; count: number; share: number | null }>
  }
  activities: Array<{
    activity_id: string
    activity_name: string
    brand_name: string
    period: string
    before_period: string
    channel: string
    bearer: string
    net_amount: number
    net_change: number | null
    guest_change: number | null
    discount_change: number | null
  }>
  wechat: Array<{ month: string; new_follow: number; unfollow: number; net: number }>
  wechat_net: number
  stores: Array<{
    store_id: string
    store_name: string
    brand_name: string
    rating: number | null
    review_count: number
    bad_count: number
    bad_rate: number | null
    collect_count: number
    checkin_count: number
    themes: Record<string, number>
  }>
  meta: Meta
}

/** 明细结构：columns 决定表头与格式化方式。 */
export interface DetailColumn {
  key: string
  label: string
  type?: string
  align?: string
}

export interface DetailData {
  title: string
  note: string
  columns: DetailColumn[]
  rows: Array<Record<string, any>>
  total: number
  sensitive?: boolean
  sub?: {
    title: string
    columns: DetailColumn[]
    rows: Array<Record<string, any>>
  }
  meta?: Meta
}

export interface AiResult {
  answerable: boolean
  summary: string
  table: null | {
    columns: DetailColumn[]
    rows: Array<Record<string, any>>
  }
  bullets: string[]
  reference: string
}

// ---------------------------------------------------------------- 数据导入
export interface ImportPreview {
  template_code: string
  template_name: string
  file_name: string
  total_rows: number
  valid_rows: number
  error_rows: number
  /** 被自动忽略的行数（如商户中心导出表尾的合计行） */
  skipped_rows?: number
  errors: Array<{ row_no: number; message: string }>
  skipped?: Array<{ row_no: number; message: string }>
  preview: Array<Record<string, any>>
  /** 派生列（由系统按公式算好）的列名与每行计算值，用于“系统计算”展示 */
  computed?: {
    columns: string[]
    rows: Array<Record<string, any>>
  }
  /**
   * 列识别结果：文件实际表头 → 模板列。
   * via_alias 为 true 表示命中的是同义列名（如“店铺ID”识别为“门店ID”），
   * 页面据此提示用户“系统认了哪一列”，避免列名不同就以为导入失败。
   */
  column_mapping?: Array<{
    field: string
    template_key: string
    header: string
    via_alias: boolean
  }>
}

export interface ImportSubmitResult {
  batch_no: string
  template_code: string
  template_name: string
  status: string
  total_rows: number
  success_rows: number
  failed_rows: number
  skipped_rows?: number
  insert_rows: number
  update_rows: number
  errors: Array<{ row_no: number; message: string }>
  skipped?: Array<{ row_no: number; message: string }>
}

export interface ImportBatch {
  id: number
  batch_no: string
  template_code: string
  template_name: string
  file_name: string
  user_name: string
  status: string
  total_rows: number
  success_rows: number
  failed_rows: number
  insert_rows: number
  update_rows: number
  created_at: string
}
