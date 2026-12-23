import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

/**
 * 开发服务器把 /api 代理到后端，避免跨域配置分散在前端各处。
 * 后端默认 http://127.0.0.1:8000
 */
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      // "@/xxx" 指向 src/xxx，与 tsconfig 的 paths 保持一致
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true
      }
    }
  },
  build: {
    outDir: 'dist',
    sourcemap: true
  }
})
