import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const BACKEND = process.env.DARWIN_BACKEND ?? 'http://localhost:8000'

// Dev proxy: /api and /runs go to the FastAPI backend (CONTRACT §5).
export default defineConfig({
  plugins: [react()],
  server: {
    host: true, // reachable on the LAN so phones can open /vote
    proxy: {
      '/api': { target: BACKEND, changeOrigin: true },
      '/runs': { target: BACKEND, changeOrigin: true },
    },
  },
})
