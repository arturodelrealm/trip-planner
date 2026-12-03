import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The SPA calls /api/*; the dev server forwards it to the backend so no CORS is needed.
const apiTarget = process.env.API_PROXY_TARGET ?? 'http://localhost:8020'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
    unstubGlobals: true,
  },
})
