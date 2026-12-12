<script>
  import { onMount } from 'svelte';
  import { api, setUnauthorizedHandler } from './lib/api.js';
  import { app, loadMeta, flushQueue, runToastAction, dismissToast, isSingle } from './lib/state.svelte.js';
  import { route } from './lib/router.svelte.js';
  import Icon from './components/Icon.svelte';
  import Login from './pages/Login.svelte';
  import Home from './pages/Home.svelte';
  import Add from './pages/Add.svelte';
  import Edit from './pages/Edit.svelte';
  import Expenses from './pages/Expenses.svelte';
  import Trash from './pages/Trash.svelte';
  import Dashboard from './pages/Dashboard.svelte';
  import Cards from './pages/Cards.svelte';
  import Trips from './pages/Trips.svelte';
  import Settings from './pages/Settings.svelte';
  import Budgets from './pages/Budgets.svelte';
  import FixedCosts from './pages/FixedCosts.svelte';
  import Income from './pages/Income.svelte';
  import More from './pages/More.svelte';
  import Fuel from './pages/Fuel.svelte';
  import Shop from './pages/Shop.svelte';
  import Plan from './pages/Plan.svelte';
  import Report from './pages/Report.svelte';
  import CurrencyToggle from './components/CurrencyToggle.svelte';

  const NAV = [
    { path: '/', label: 'This month', short: 'Home', icon: 'home' },
    { path: '/expenses', label: 'Expenses', short: 'List', icon: 'list' },
    { path: '/trash', label: 'Recently deleted', icon: 'trash' },
    { path: '/dashboard', label: 'Dashboard', short: 'Charts', icon: 'chart' },
    { path: '/plan', label: 'Plan & goals', icon: 'flag' },
    { path: '/budgets', label: 'Budgets', icon: 'target' },
    { path: '/fixed', label: 'Fixed costs', icon: 'repeat' },
    { path: '/income', label: 'Income', icon: 'income' },
    { path: '/cards', label: 'Payment methods', icon: 'card' },
    { path: '/trips', label: 'Trips', icon: 'plane' },
    { path: '/fuel', label: 'Fuel', icon: 'fuel' },
    { path: '/shop', label: 'Shops', icon: 'search' },
    { path: '/settings', label: 'Settings', icon: 'settings' },
  ];
  const TITLES = {
    '/': 'This month',
    '/add': 'Add expense',
    '/expenses': 'Expenses',
    '/trash': 'Recently deleted',
    '/dashboard': 'Dashboard',
    '/cards': 'Payment methods',
    '/trips': 'Trips',
    '/settings': 'Settings',
    '/budgets': 'Budgets',
    '/fixed': 'Fixed costs',
    '/income': 'Income',
    '/more': 'More',
    '/fuel': 'Fuel',
    '/shop': 'Shop',
    '/plan': 'Plan & goals',
    '/report': 'Report',
  };

  async function start() {
    try {
      const me = await api('/auth/me');
      app.loggedIn = me.logged_in;
      if (app.loggedIn) {
        await loadMeta();
        flushQueue();
      }
    } catch {
      // Offline: if we have cached data, let the user add expenses anyway.
      app.loggedIn = !!app.meta;
    }
    app.ready = true;
  }

  async function loggedIn() {
    app.loggedIn = true;
    await loadMeta();
    flushQueue();
  }

  onMount(() => {
    setUnauthorizedHandler(() => (app.loggedIn = false));
    start();
  });

  let editId = $derived(route.path.startsWith('/expense/') ? Number(route.path.split('/')[2]) : null);
  const MORE = { path: '/more', short: 'More', icon: 'more' };
  const MORE_PATHS = [
    '/more',
    '/trash',
    '/plan',
    '/budgets',
    '/fixed',
    '/income',
    '/cards',
    '/trips',
    '/fuel',
    '/shop',
    '/report',
    '/settings',
  ];
  // Keep the four primary destinations stable: adding /trash to NAV must not
  // shift the mobile Dashboard slot. Recently deleted lives under More.
  let mobileNav = [NAV[0], NAV[1], null, NAV.find((n) => n.path === '/dashboard'), MORE];
  const active = (p) => (p === '/' ? route.path === '/' : route.path.startsWith(p));
</script>

{#if !app.ready}
  <div class="loading">Loading…</div>
{:else if !app.loggedIn}
  <Login onlogin={loggedIn} />
{:else}
  <div class="shell" class:mobile={app.isMobile}>
    {#if !app.isMobile}
      <nav class="sidebar">
        <div class="brand"><img src="/icons/icon-192.png" alt="" />Expenses</div>
        {#each NAV as n}
          <a class="navlink" class:active={active(n.path)} href={'#' + n.path}><Icon name={n.icon} />{n.label}</a>
        {/each}
        <div class="bottom">
          {#if !isSingle()}
            <div class="row small muted" style="justify-content:space-between;padding:0 4px">
              Amounts in <CurrencyToggle />
            </div>
          {/if}
          {#if !app.online}<span class="badge warn">Offline</span>{/if}
          {#if app.pending}<span class="badge warn">{app.pending} to sync</span>{/if}
          <a class="btn primary" href="#/add"><Icon name="plus" size={18} /> Add expense</a>
        </div>
      </nav>
    {:else}
      <header class="topbar">
        <h1>{editId ? 'Edit expense' : (TITLES[route.path] ?? 'Expenses')}</h1>
        <span class="spacer"></span>
        {#if !app.online}<span class="badge warn">Offline</span>{/if}
        {#if app.pending}<span class="badge warn">{app.pending} to sync</span>{/if}
        <CurrencyToggle compact />
      </header>
    {/if}

    <main class="main">
      {#if editId}
        {#key editId}<Edit id={editId} />{/key}
      {:else if route.path === '/'}
        <Home />
      {:else if route.path === '/add'}
        <Add />
      {:else if route.path === '/expenses'}
        <Expenses />
      {:else if route.path === '/trash'}
        <Trash />
      {:else if route.path === '/dashboard'}
        <Dashboard />
      {:else if route.path === '/cards'}
        <Cards />
      {:else if route.path === '/trips'}
        <Trips />
      {:else if route.path === '/settings'}
        <Settings onlogout={() => (app.loggedIn = false)} />
      {:else if route.path === '/budgets'}
        <Budgets />
      {:else if route.path === '/fixed'}
        <FixedCosts />
      {:else if route.path === '/income'}
        <Income />
      {:else if route.path === '/more'}
        <More />
      {:else if route.path === '/fuel'}
        <Fuel />
      {:else if route.path === '/shop'}
        <Shop />
      {:else if route.path === '/plan'}
        <Plan />
      {:else if route.path === '/report'}
        <Report />
      {:else}
        <div class="empty">Page not found. <a href="#/">Go home</a></div>
      {/if}
    </main>

    {#if app.isMobile}
      <nav class="bottom-nav">
        {#each mobileNav as n}
          {#if n}
            <a
              href={'#' + n.path}
              class:active={n === MORE ? MORE_PATHS.some((p) => route.path.startsWith(p)) : active(n.path)}
            >
              <Icon name={n.icon} />{n.short}
            </a>
          {:else}
            <a href="#/add" aria-label="Add expense"><span class="add"><Icon name="plus" /></span></a>
          {/if}
        {/each}
      </nav>
    {/if}
  </div>
{/if}

{#if app.toast}
  <div
    class="toast"
    class:err={app.toast.kind === 'err'}
    class:warn={app.toast.kind === 'warn'}
    role="status"
  >
    <span>{app.toast.msg}</span>
    {#if app.toast.action}
      <button class="toast-action" onclick={runToastAction}>{app.toast.action.label}</button>
    {/if}
    <button class="toast-close" onclick={dismissToast} aria-label="Dismiss notification">×</button>
  </div>
{/if}
