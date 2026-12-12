// Vitest setup: jest-dom matchers plus a clean app state for every test.
// The matchMedia stub lives in ./test-env.js, which must run first
// (setupFiles order); it is imported again here only for directness.
import './test-env.js';
import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/svelte';
import { afterEach } from 'vitest';
import { app } from './lib/state.svelte.js';
import { route } from './lib/router.svelte.js';

afterEach(() => {
  cleanup();
  localStorage.clear();
  // app and route are module-level $state singletons.
  app.ready = false;
  app.loggedIn = false;
  app.meta = null;
  app.isMobile = false;
  app.online = true;
  app.pending = 0;
  app.toast = null;
  app.ccy = 'CHF';
  app.basis = 'spread';
  route.path = '/';
  route.query = {};
});
