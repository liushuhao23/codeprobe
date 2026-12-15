import vue from '@vitejs/plugin-vue'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  // 开发与预览使用同一个 API 转发规则，容器仍使用它自己的 API_TARGET。
  const env = loadEnv(mode, process.cwd(), 'API_')
  const proxy = { '/api': env.API_TARGET ?? 'http://127.0.0.1:8000' }

  return {
    plugins: [vue()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy,
    },
    preview: { proxy },
  }
})
