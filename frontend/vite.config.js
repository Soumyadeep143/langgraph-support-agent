import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In dev and in `vite preview`, /api is proxied to the local FastAPI app so the
// same relative base works locally and on Vercel (which rewrites /api/* to the
// Render service).
const proxy = {
  '/api': {
    target: process.env.SUPPORT_API || 'http://localhost:8000',
    changeOrigin: true,
    rewrite: (path) => path.replace(/^\/api/, ''),
  },
}

export default defineConfig({
  plugins: [react()],
  server: { proxy },
  preview: { proxy },
  build: {
    target: 'es2020',
    cssCodeSplit: false,
  },
})
