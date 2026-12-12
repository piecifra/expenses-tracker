import { render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App.svelte';
import { app } from './lib/state.svelte.js';
import { route } from './lib/router.svelte.js';
import { jsonResponse, makeMeta } from './test-fixtures.js';

// Login-less mode is the default: /api/auth/me reports logged_in=true when the
// backend has no APP_PASSWORD. The shell should render without a login form.
beforeEach(() => {
  app.online = false;
  route.path = '/add';
  route.query = {};
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url) => {
      if (String(url) === '/api/auth/me') return jsonResponse({ logged_in: true });
      if (String(url) === '/api/meta') return jsonResponse(makeMeta());
      return jsonResponse({});
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('App shell', () => {
  it('renders navigation and the Add page when no password is required', async () => {
    render(App);

    await waitFor(() => expect(document.querySelector('.shell')).not.toBeNull());

    expect(app.loggedIn).toBe(true);
    expect(screen.getByRole('link', { name: 'This month' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Add expense/ })).toBeInTheDocument();
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add expense' })).toBeInTheDocument();
  });
});
