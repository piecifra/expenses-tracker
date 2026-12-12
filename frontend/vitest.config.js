import { defineConfig } from 'vitest/config';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// Component tests run in jsdom. `test-env.js` must run before `test-setup.js`:
// state.svelte.js reads window.matchMedia at module scope, and jsdom lacks it.
export default defineConfig({
  plugins: [svelte()],
  resolve: {
    // Vitest resolves in SSR mode by default, which loads Svelte's server
    // runtime where `mount` is unavailable. Force the browser build.
    conditions: ['browser'],
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-env.js', './src/test-setup.js'],
    include: ['src/**/*.test.js'],
  },
});
