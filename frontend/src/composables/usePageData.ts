import { onUnmounted, ref, watch } from 'vue'
import { useFilterStore } from '@/stores/filter'

/**
 * 页面取数组合式函数。
 *
 * 统一处理：
 * - 筛选变化自动重新请求（依赖 store.params）；
 * - loading / error 状态；
 * - 把响应里的 meta 回写到全局，供面包屑与明细使用。
 *
 * 竞态说明：watch 未做请求去重/取消，连续快速切换筛选时，先发的慢请求可能后返回并覆盖新结果。
 * 当前数据量小、接口快，暂不引入 AbortController；若后续接口变慢，需要在此加请求序号做丢弃。
 * 失败时把 data 置空而不保留上一次结果，避免“筛选已变、画面还是旧数据”被误读。
 */
export function usePageData<T>(fetcher: (params: Record<string, any>) => Promise<T>) {
  const store = useFilterStore()
  const data = ref<T | null>(null)
  const loading = ref(false)
  const error = ref('')

  async function load() {
    loading.value = true
    error.value = ''
    try {
      const result = await fetcher(store.params)
      data.value = result as T
      const meta = (result as any)?.meta
      if (meta) store.setMeta(meta)
    } catch (err: any) {
      error.value = err?.response?.data?.detail || err?.message || '数据加载失败'
      data.value = null
    } finally {
      loading.value = false
    }
  }

  watch(() => store.params, load, { deep: true, immediate: true })

  // 版块内弹窗导入成功后派发 wd:data-imported，当前页需要按新数据重算，统一在此监听重载。
  // 用 window 事件而非 Pinia 状态，是为了让任何卡片组件导入后都能触发，不需要逐页传回调。
  const onImported = () => load()
  window.addEventListener('wd:data-imported', onImported)
  onUnmounted(() => window.removeEventListener('wd:data-imported', onImported))

  return { data, loading, error, reload: load }
}
