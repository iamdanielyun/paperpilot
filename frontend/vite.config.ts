import { defineConfig, loadEnv } from 'vite'

declare const process: { cwd(): string }
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// GitHub Pages serves a project site from a subpath, so `base` must match the
// repository name (or '/' behind a custom domain). VITE_BASE lets CI set it
// without editing this file.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  return {
  base: env.VITE_BASE ?? '/paperpilot/',
  plugins: [react(), tailwindcss()],
  build: {
    outDir: 'dist',
    sourcemap: true,
    rollupOptions: {
      output: {
        // Split the framework out by path, not by package entry: naming
        // 'react-dom' alone leaves react-dom/client in the app chunk, so
        // every app edit would bust the framework's cache entry.
        manualChunks(id: string) {
          if (/node_modules\/(react|react-dom|react-router|react-router-dom|scheduler)\//.test(id)) {
            return 'react'
          }
          return undefined
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      // Local dev only: lets the SPA call the API same-origin so cookies work
      // without any CORS configuration.
      '/api': { target: 'http://localhost:8000', changeOrigin: true },
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
  }
})
