/** @file 同时验证 Vue SFC 和 React JSX，覆盖率包含没有被测试导入的源码。 */
import { defineConfig } from 'vitest/config';
import vue from '@vitejs/plugin-vue';
import react from '@vitejs/plugin-react';
export default defineConfig({
  plugins: [vue(), react()],
  test: {
    environment: 'jsdom',
    include: ['tests/**/*.test.{js,jsx}'],
    coverage: { provider: 'v8', include: ['src/**/*.{mjs,jsx,vue}'], reporter: ['json-summary', 'json', 'text'] },
  },
});
