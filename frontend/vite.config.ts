import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In development Vite serves the UI and forwards API calls to the application API,
// so the browser sees one origin exactly as it does in Docker and on Cloud Run.
const apiTarget = process.env.VITE_API_TARGET ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': apiTarget,
      '/readyz': apiTarget,
    },
  },
})
