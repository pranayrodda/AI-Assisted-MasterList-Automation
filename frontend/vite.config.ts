import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const proxyTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The repository is often served from a Windows drive (/mnt/c) inside WSL,
    // where native file-system events are unreliable. Polling keeps the dev
    // server from serving stale modules after source edits.
    watch: { usePolling: true, interval: 300 },
    proxy: {
      '/masterlist': { target: proxyTarget, changeOrigin: true },
      '/health': { target: proxyTarget, changeOrigin: true },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/test/setup.ts',
    css: false,
  },
});
