import vue from '@vitejs/plugin-vue'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'API_')
  const proxy = { '/api': env.API_TARGET ?? 'http://127.0.0.1:8000' }

  return {
    plugins: [vue()],
    server: {
      host: '127.0.0.1',
      port: 5174,
      strictPort: true,
      proxy,
    },
    preview: {
      host: '127.0.0.1',
      port: 5174,
      proxy,
    },
  }
})
