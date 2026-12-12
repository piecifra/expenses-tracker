<script>
  import { route, go } from '../lib/router.svelte.js';
  import Subtabs from '../components/Subtabs.svelte';
  import DashboardOverview from './DashboardOverview.svelte';
  import Compare from './Compare.svelte';

  // Adding a future section (e.g. Explore) is one entry here plus its panel.
  const tabs = [
    { id: 'overview', label: 'Overview' },
    { id: 'compare', label: 'Compare' },
  ];
  let tab = $derived(route.query.tab === 'compare' ? 'compare' : 'overview');

  function select(id) {
    go('/dashboard', { ...route.query, tab: id }, { replace: true });
  }
</script>

<Subtabs {tabs} active={tab} onSelect={select} label="Dashboard sections" idBase="dashboard" />

{#if tab === 'compare'}
  <div role="tabpanel" id="dashboard-panel-compare" aria-labelledby="dashboard-tab-compare">
    <Compare />
  </div>
{:else}
  <div role="tabpanel" id="dashboard-panel-overview" aria-labelledby="dashboard-tab-overview">
    <DashboardOverview />
  </div>
{/if}
