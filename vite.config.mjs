import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  root: 'src',
  base: './',
  plugins: [react()],
  css: {
    modules: {
      // CSS Modules 的类名在 JS 中统一使用 camelCase（.btn-ghost -> styles.btnGhost）
      localsConvention: 'camelCaseOnly',
    },
  },
  build: {
    outDir: '../dist',
    emptyOutDir: true,
    target: 'es2020',
  },
});
