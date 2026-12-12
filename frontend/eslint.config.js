import js from '@eslint/js';
import svelte from 'eslint-plugin-svelte';
import globals from 'globals';

export default [
  js.configs.recommended,
  ...svelte.configs['flat/recommended'],
  {
    languageOptions: {
      globals: { ...globals.browser },
    },
  },
  {
    // Node globals for the Playwright config, the e2e server script and specs.
    files: [
      'e2e/**/*.js',
      'scripts/**/*.mjs',
      'playwright.config.js',
      'vitest.config.js',
      'vite.config.js',
      'eslint.config.js',
    ],
    languageOptions: {
      globals: { ...globals.node },
    },
  },
  {
    // These rules change rendered output or reactivity; keep them off so the
    // lint harness stays behaviour-neutral (same choice as the v1.0.0 config).
    rules: {
      'svelte/require-each-key': 'off',
      'svelte/no-useless-mustaches': 'off',
      'svelte/prefer-svelte-reactivity': 'off',
    },
  },
  {
    // `_` marks intentionally unused placeholders.
    rules: {
      'no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
    },
  },
  {
    ignores: [
      'dist/',
      'node_modules/',
      'test-results/',
      'playwright-report/',
      'coverage/',
      '.playwright-data/',
      '.playwright-data-readonly/',
    ],
  },
];
