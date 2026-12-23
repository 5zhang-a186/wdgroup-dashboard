import { defineStore } from 'pinia'
import { api } from '@/api'
import { getRole, setRole } from '@/api/client'
import type { FilterDict, Meta } from '@/types'

/**
 * 全局筛选与权限状态。
 *
 * - 所有页面共用同一份筛选，切换页面时自动沿用（需求：进入专题和明细沿用当前筛选）。
 * - 筛选与 URL query 双向同步，刷新/分享链接可复现同样的视图。
 * - capabilities 来自后端，页面按能力位隐藏或置灰敏感内容（后端仍会二次校验）。
 *
 * 权限与筛选的交互（改动 loadDict / switchRole 时务必保持）：
 * - 字典接口同时下发“可选门店列表”和“当前用户被收窄后的 scope”，受限账号会把筛选值强制回写
 *   到 scope 允许的范围，避免前端出现“筛了一个自己没权限的门店”而看到空数据；
 * - 选定具体门店时，品牌/区域会被联动改写为该门店归属，保证三个筛选条件互不矛盾；
 * - switchRole 只用于演示：会清空品牌/区域/门店筛选并重新拉字典，但不会清掉已保存的 token。
 */
export const useFilterStore = defineStore('filters', {
  state: () => ({
    period: 'month',
    start: '',
    end: '',
    brand: 'ALL',
    region: 'ALL',
    store: 'ALL',
    platform: 'ALL',
    category: 'ALL',
    meal: 'ALL',
    role: getRole(),
    dict: null as FilterDict | null,
    loading: false,
    lastMeta: null as Meta | null
  }),

  getters: {
    /** 传给后端的查询参数 */
    params(state) {
      const base: Record<string, any> = {
        period: state.period,
        brand: state.brand,
        region: state.region,
        store: state.store,
        platform: state.platform,
        category: state.category,
        meal: state.meal
      }
      if (state.period === 'custom') {
        base.start = state.start
        base.end = state.end
      }
      return base
    },
    canViewCost(state) {
      return state.dict?.capabilities?.view_cost ?? false
    },
    canViewMemberDetail(state) {
      return state.dict?.capabilities?.view_member_detail ?? false
    },
    /**
     * 被权限收窄后的门店列表（筛选器只显示可见门店）。
     * 只按“被限定的维度”过滤：scope.brand/region 为 'ALL' 或 null 表示该维度不受限，不能拿来过滤。
     */
    visibleStores(state) {
      const stores = state.dict?.stores ?? []
      const scope = state.dict?.scope
      if (!scope?.restricted) return stores
      return stores.filter((s) => {
        if (scope.store && scope.store !== 'ALL' && s.id !== scope.store) return false
        if (scope.brand && scope.brand !== 'ALL' && s.brand_id !== scope.brand) return false
        if (scope.region && scope.region !== 'ALL' && s.region_id !== scope.region) return false
        return true
      })
    }
  },

  actions: {
    /**
     * 首次进入时拉取字典。
     * 顺序很重要：必须先拿到 dict 再回写筛选值，且回写后联动品牌/区域，最后页面再由 watch(store.params) 触发取数。
     */
    async loadDict() {
      this.loading = true
      try {
        this.dict = await api.dict()
        // 权限收窄后，筛选值必须同步到允许范围，避免出现“筛了无权限门店”
        const scope = this.dict.scope
        if (this.dict.capabilities) {
          // 注意：scope.brand/region 在未限定该维度时值为 'ALL'（如区域负责人的 brand='ALL'），
          // 只能在该维度真的被限定时才回写，否则会把用户选的品牌/区域筛掉。
          if (scope.brand && scope.brand !== 'ALL' && this.brand !== scope.brand) this.brand = scope.brand
          if (scope.region && scope.region !== 'ALL' && this.region !== scope.region) this.region = scope.region
          if (scope.store && this.store !== scope.store) this.store = scope.store
        }
        if (this.store !== 'ALL') {
          const target = this.dict.stores.find((s) => s.id === this.store)
          if (target) {
            this.brand = target.brand_id
            this.region = target.region_id
          }
        }
      } finally {
        this.loading = false
      }
    },

    /** 切换角色并刷新字典（演示用） */
    async switchRole(role: string) {
      this.role = role
      setRole(role)
      this.brand = 'ALL'
      this.region = 'ALL'
      this.store = 'ALL'
      await this.loadDict()
    },

    /** 从 URL 恢复筛选（分享/刷新保持一致） */
    restoreFromQuery(query: Record<string, string>) {
      if (query.period) this.period = query.period
      if (query.start) this.start = query.start
      if (query.end) this.end = query.end
      if (query.brand) this.brand = query.brand
      if (query.region) this.region = query.region
      if (query.store) this.store = query.store
      if (query.platform) this.platform = query.platform
    },

    /** 写出到 URL */
    toQuery() {
      return {
        period: this.period,
        start: this.start || undefined,
        end: this.end || undefined,
        brand: this.brand,
        region: this.region,
        store: this.store,
        platform: this.platform
      }
    },

    setMeta(meta?: Meta) {
      if (meta) this.lastMeta = meta
    },

    /** 下钻到某个门店 */
    drillStore(storeId: string) {
      const target = this.dict?.stores.find((s) => s.id === storeId)
      if (!target) return
      this.store = storeId
      this.brand = target.brand_id
      this.region = target.region_id
    },

    /** 回到集团视角（受权限限制时回到允许范围；scope 未限定的维度是 'ALL'，原样即可） */
    backToGroup() {
      const scope = this.dict?.scope
      this.store = scope?.store || 'ALL'
      this.brand = scope?.brand || 'ALL'
      this.region = scope?.region || 'ALL'
    },

    reset() {
      this.period = 'month'
      this.start = ''
      this.end = ''
      this.brand = 'ALL'
      this.region = 'ALL'
      this.store = 'ALL'
      this.platform = 'ALL'
      this.category = 'ALL'
      this.meal = 'ALL'
    }
  }
})
