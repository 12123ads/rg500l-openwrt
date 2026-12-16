import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  base: './',
  build: {
    target: ['es2020', 'safari15'],
    manifest: true,
    outDir: 'htdocs',
    assetsDir: 'assets',
    sourcemap: false,
    rollupOptions: { input: 'src/main.ts' }
  }
})
