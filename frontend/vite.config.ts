import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'
import { VitePWA } from 'vite-plugin-pwa'

export default defineConfig(({ mode }) => {
  // '' prefix loads non-VITE_ vars too; they stay in Node and are never sent to the browser.
  const env = loadEnv(mode, import.meta.dirname, '')
  const proxyTarget = env.DEV_API_PROXY_TARGET || 'http://127.0.0.1:8000'
  const proxy = { '/api': { target: proxyTarget, changeOrigin: true } }

  return {
    plugins: [
      react(),
      tailwindcss(),
      // PWA (Phase 7). The service worker caches ONLY the application shell (built JS/CSS/HTML,
      // fonts, icons) so the app opens offline. API responses are never cached by the service
      // worker: offline data lives in IndexedDB, per user, under the app's control.
      VitePWA({
        registerType: 'prompt',
        injectRegister: false,
        includeAssets: ['favicon.svg', 'apple-touch-icon.png'],
        manifest: {
          name: 'InvTrack Industrial',
          short_name: 'InvTrack',
          description: 'Perishable inventory and supply chain management',
          theme_color: '#1b2236',
          background_color: '#1b2236',
          display: 'standalone',
          start_url: '/',
          scope: '/',
          icons: [
            { src: 'pwa-192x192.png', sizes: '192x192', type: 'image/png' },
            { src: 'pwa-512x512.png', sizes: '512x512', type: 'image/png' },
            { src: 'pwa-maskable-512x512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
          ],
        },
        workbox: {
          globPatterns: ['**/*.{js,css,html,svg,png,woff2}'],
          navigateFallback: '/index.html',
          navigateFallbackDenylist: [/^\/api\//],
          runtimeCaching: [],
          cleanupOutdatedCaches: true,
          // Relays Background Sync events to open tabs (the access token lives only in the page).
          importScripts: ['sw-sync.js'],
        },
        devOptions: { enabled: false },
      }),
    ],
    resolve: {
      alias: { '@': path.resolve(import.meta.dirname, './src') },
    },
    server: { port: 5173, proxy },
    // `npm run preview` serves the production build (with the service worker) for offline tests.
    preview: { port: 4173, proxy },
  }
})
