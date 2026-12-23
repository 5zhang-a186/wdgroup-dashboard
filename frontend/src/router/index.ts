import { createRouter, createWebHashHistory } from 'vue-router'

/**
 * 路由。
 *
 * 使用 hash 模式，便于直接部署到静态服务器或用文件路径打开预览，无需额外 rewrite。
 * 每个页面对应需求文档中的一个专题页。
 */
const routes = [
  { path: '/', redirect: '/overview' },
  {
    path: '/overview',
    name: 'overview',
    component: () => import('@/views/OverviewView.vue'),
    meta: { title: '首页经营总览' }
  },
  {
    path: '/sales',
    name: 'sales',
    component: () => import('@/views/SalesView.vue'),
    meta: { title: '经营与折扣' }
  },
  {
    path: '/items',
    name: 'items',
    component: () => import('@/views/ItemsView.vue'),
    meta: { title: '菜品与套餐' }
  },
  {
    path: '/members',
    name: 'members',
    component: () => import('@/views/MembersView.vue'),
    meta: { title: '会员' }
  },
  {
    path: '/delivery',
    name: 'delivery',
    component: () => import('@/views/DeliveryView.vue'),
    meta: { title: '外卖与毛利' }
  },
  {
    path: '/marketing',
    name: 'marketing',
    component: () => import('@/views/MarketingView.vue'),
    meta: { title: '营销与口碑' }
  },
  {
    path: '/import',
    name: 'import',
    component: () => import('@/views/ImportView.vue'),
    meta: { title: '导入记录' }
  }
]

const router = createRouter({
  history: createWebHashHistory(),
  routes
})

router.afterEach((to) => {
  document.title = `${to.meta.title || '看板'} · WD 集团市场部运营数据看板`
})

export default router
