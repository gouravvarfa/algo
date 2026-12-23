/// <reference types="vitest" />
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'

// Every build gets its own id: compiled into the page (__BUILD_ID__) and written to /app/version.json. An open page asks for that file
// and reloads itself when a newer build is live (src/lib/version.ts; owner, 23 Dec 2026: the app updates itself after every deploy, as
// the scanner does).
const BUILD_ID = new Date().toISOString()
const versionFile: Plugin = {
  name: 'version-file',
  apply: 'build',
  generateBundle() { this.emitFile({ type: 'asset', fileName: 'version.json', source: JSON.stringify({ build: BUILD_ID }) }) },
}

// The app is served by FastAPI under /app/ (see app/main.py). In development `npm run dev` proxies the API to the running server.
export default defineConfig({
  base: '/app/',
  plugins: [react(), versionFile],
  define: { __BUILD_ID__: JSON.stringify(BUILD_ID) },
  build: { outDir: 'dist', sourcemap: false, chunkSizeWarningLimit: 900 },
  server: { port: 5173, proxy: { '/api': 'http://127.0.0.1:8020', '/healthz': 'http://127.0.0.1:8020', '/metrics': 'http://127.0.0.1:8020' } },
  test: { globals: true, environment: 'jsdom', setupFiles: './src/test/setup.ts', css: false },
})
