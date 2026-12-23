import { defineConfig } from 'vite';
import { notices } from './notices';
import react from '@vitejs/plugin-react';

// Only the React UI is served by Vite. All backend URLs remain owned by FastAPI.
const backend = process.env.AEAI_BACKEND_URL || 'http://127.0.0.1:8000';
export default defineConfig({
  base: '/app/',
  plugins: [react(), notices()],
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          charts: ['recharts'],
          framework: ['react', 'react-dom', 'react-dom/client', 'react-router-dom', '@tanstack/react-query'],
        },
      },
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: Object.fromEntries(
      [
        '/docs',
        '/openapi.json',
        '/legacy-app',
        '/runs',
        '/auth',
        '/data-sources',
        '/connectors',
        '/investigations',
        '/payment-review',
        '/admin',
        '/health',
        '/metrics',
        '/run-inspector',
        '/monitoring',
        '/operations',
        '/performance',
        '/scaling',
        '/ingestion',
      ].map((path) => [path, { target: backend, changeOrigin: true }]),
    ),
  },
});
