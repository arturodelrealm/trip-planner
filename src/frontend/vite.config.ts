import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The SPA calls /api/*; the dev server forwards it to the backend so no CORS is needed.
const apiTarget = process.env.API_PROXY_TARGET ?? 'http://localhost:8020'
const assistantTarget = process.env.ASSISTANT_PROXY_TARGET ?? 'http://localhost:8021'
// File events from a Windows or macOS host do not reach a container through a bind mount, so
// the compose dev server polls; a dev server running natively keeps native file events.
const usePolling = process.env.VITE_USE_POLLING === 'true'

export default defineConfig({
  plugins: [react()],
  server: {
    watch: usePolling ? { usePolling: true, interval: 300 } : undefined,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
      '/assistant': {
        target: assistantTarget,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/assistant/, ''),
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
