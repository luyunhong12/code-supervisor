/** @file 对 Vue、React 和 JavaScript 示例统一执行代码检查。 */
import js from '@eslint/js';
import globals from 'globals';
import vue from 'eslint-plugin-vue';
import react from 'eslint-plugin-react';
import hooks from 'eslint-plugin-react-hooks';

export default [
  { ...js.configs.recommended, files: ['**/*.{js,mjs,cjs,jsx,vue}'] },
  ...vue.configs['flat/recommended'],
  {
    files: ['**/*.{js,mjs,cjs,jsx,vue}'],
    languageOptions: { globals: globals.browser },
    rules: { eqeqeq: ['error', 'always'], 'no-eval': 'error', 'no-implied-eval': 'error', 'no-new-func': 'error', 'no-var': 'error', 'prefer-const': 'error' },
  },
  { ...react.configs.flat.recommended, files: ['**/*.jsx'], settings: { react: { version: '18.3' } } },
  { ...react.configs.flat['jsx-runtime'], files: ['**/*.jsx'] },
  { ...hooks.configs.flat.recommended, files: ['**/*.{js,mjs,jsx}'] },
];
