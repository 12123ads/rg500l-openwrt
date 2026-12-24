import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  base: '/rg500l-webui/',
  build: {
    outDir: 'dist',
    target: ['es2020', 'safari15'],
    assetsDir: 'assets',
    sourcemap: false,
    manifest: true,
  },
  server: { port: 5176, strictPort: true },
  preview: { port: 4176, strictPort: true },
})
