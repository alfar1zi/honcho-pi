import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      // Store-backed endpoints live in the stdlib server (omp_memory.web);
      // run it on 4174 in dev. Graph cosmetics stay on the express server.
      '/api/record': { target: 'http://localhost:4174', changeOrigin: true },
      '/api/stats': { target: 'http://localhost:4174', changeOrigin: true },
      '/api/image': { target: 'http://localhost:4174', changeOrigin: true },
      '/media': { target: 'http://localhost:4174', changeOrigin: true },
      '/api': { target: 'http://localhost:4001', changeOrigin: true },
      '/socket.io': { target: 'http://localhost:4001', ws: true, changeOrigin: true },
      '/events': { target: 'http://localhost:4001', changeOrigin: true },
    },
  },
})
