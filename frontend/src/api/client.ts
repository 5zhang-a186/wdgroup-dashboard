import axios from 'axios'
import type { Envelope } from '@/types'

/**
 * 请求层。
 *
 * 鉴权：优先使用登录后保存的 token；
 * 演示环境（dev）可用 X-Role 头部切换角色，便于逐个角色验收权限。
 *
 * 约定与注意：
 * - 两个请求头同时携带时，后端以 Bearer 为准，X-Role 仅在后端 dev/test 环境生效，
 *   因此“角色切换按钮”在真实登录后不会生效（也不需要生效，角色来自令牌对应的用户）。
 * - 角色与令牌写入 localStorage，刷新后保持；切换角色不会清除已有 token，
 *   若出现“切了角色数字没变”，先检查 localStorage 中的 wd_token 是否还在。
 * - 响应统一为 { code, message, data }，只有 unwrap 负责拆包，页面代码不直接读 body。
 */
export const http = axios.create({
  baseURL: '/api/v1',
  timeout: 60000
})

/** 当前角色：与后端 app_user 一一对应（U_EXEC/U_MKT/...） */
let currentRole = localStorage.getItem('wd_role') || 'exec'
let currentToken = localStorage.getItem('wd_token') || ''

export function setRole(role: string) {
  currentRole = role
  localStorage.setItem('wd_role', role)
}

export function getRole() {
  return currentRole
}

export function setToken(token: string) {
  currentToken = token
  if (token) localStorage.setItem('wd_token', token)
  else localStorage.removeItem('wd_token')
}

http.interceptors.request.use((config) => {
  config.headers = config.headers || {}
  config.headers['X-Role'] = currentRole
  if (currentToken) config.headers['Authorization'] = `Bearer ${currentToken}`
  return config
})

/**
 * 统一解包：后端返回 { code, message, data }。
 *
 * 业务失败（code !== 0）抛 Error，由调用方或 usePageData 统一转成页面错误提示；
 * HTTP 层失败（4xx/5xx）不在这里吞掉，保持 axios 原始异常（含 response.data.detail），
 * 这样权限不足（403）与参数错误（400）能在页面上区分显示。
 */
async function unwrap<T>(promise: Promise<{ data: Envelope<T> }>): Promise<T> {
  const response = await promise
  const body = response.data
  if (body && typeof body.code === 'number' && body.code !== 0) {
    throw new Error(body.message || '接口返回异常')
  }
  return body.data
}

/** 把筛选条件转成 query 参数，空值不下发。 */
export function toParams(filters: Record<string, any>): Record<string, any> {
  const params: Record<string, any> = {}
  Object.entries(filters).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    params[key] = value
  })
  return params
}

export { unwrap }
