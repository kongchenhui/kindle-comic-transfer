import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const fromRoot = (relative) => fileURLToPath(new URL(relative, import.meta.url));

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
  server: {
    host: '127.0.0.1',
    port: 5173,
  },
  build: {
    outDir: '../dist',
    emptyOutDir: true,
    target: 'es2020',
    rollupOptions: {
      input: {
        main: fromRoot('./src/index.html'),
        settings: fromRoot('./src/settings.html'),
      },
    },
  },
});
