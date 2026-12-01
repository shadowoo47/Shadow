import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

// The dashboard bakes in NO environment values: the Shadow server hands it the
// public settings (Supabase URL + publishable key, default username) at runtime
// via GET /api/setup/status. So the project-root .env.local is read only by the
// backend, and saving keys in setup / Power Up never restarts this dev server.
//
// xfwd: forward the real client address (X-Forwarded-For/-Host) so the backend
// can tell a browser on this computer from one on the LAN — the first-run
// setup window only opens for this computer.
const backendProxy = {
  '/api': {
    target: 'http://127.0.0.1:7860',
    changeOrigin: true,
    xfwd: true,
  },
  '/ws': {
    target: 'ws://127.0.0.1:7860',
    ws: true,
    xfwd: true,
  },
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
    dedupe: ['react', 'react-dom'],
  },
  optimizeDeps: {
    include: ['react', 'react-dom', 'react/jsx-runtime', 'gsap', 'react-router', '@supabase/supabase-js'],
  },
  build: {
    // Never ship source maps of the production dashboard.
    sourcemap: false,
  },
  server: {
    host: '0.0.0.0',
    port: parseInt(process.env.PORT || '8443'),
    strictPort: true,
    // Opening a browser makes no sense inside the Figma Make sandbox.
    open: !process.env.FIGMA,
    allowedHosts: true,
    proxy: backendProxy,
    watch: {
      // Runtime data (classifier learning DB, tokens) must never trigger HMR.
      ignored: ['**/.runtime/**', '**/out/**', '**/Data/**'],
    },
  },
  preview: {
    host: '0.0.0.0',
    port: parseInt(process.env.PORT || '8443'),
    open: !process.env.FIGMA,
    allowedHosts: true,
    proxy: backendProxy,
  },
})
