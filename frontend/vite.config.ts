import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    // Proxy API requests to the FastAPI backend to avoid CORS issues
    proxy: {
      '/api': {
        target: 'http://localhost:8765',
        changeOrigin: true,
      }
    }
  },
  build: {
    // Output the built files directly into the FastAPI static folder
    outDir: '../static/dist',
    emptyOutDir: true,
  }
})