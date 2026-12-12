<script>
  import Icon from '../components/Icon.svelte';
  import CurrencyToggle from '../components/CurrencyToggle.svelte';
  import BasisToggle from '../components/BasisToggle.svelte';
  import { isSingle } from '../lib/state.svelte.js';
  const single = isSingle();
  const LINKS = [
    ['/plan', 'Plan & goals', 'flag', 'Next 3 months, savings goals'],
    ['/budgets', 'Budgets', 'target', 'Monthly limits per category'],
    ['/fixed', 'Fixed costs', 'repeat', 'Rent, bills, subscriptions'],
    ['/income', 'Income', 'income', 'Salary and savings rate'],
    ['/cards', 'Payment methods', 'card', 'Totals per card / account, statement check'],
    ['/trips', 'Trips', 'plane', 'Cost of each trip'],
    ['/fuel', 'Fuel', 'fuel', 'Fill-ups, l/100 km, cost per km'],
    ['/shop', 'Shops', 'search', 'History of any shop'],
    ['/trash', 'Recently deleted', 'trash', 'Restore expenses or remove them forever'],
    ['/settings', 'Settings', 'settings', 'Categories, import, backups'],
  ];
</script>

<div class="list">
  {#each LINKS as [path, title, icon, sub]}
    <a class="item" href={'#' + path}>
      <div class="ico" style="--c:var(--accent)"><Icon name={icon} size={19} /></div>
      <div class="main-txt">
        <div class="title">{title}</div>
        <div class="meta">{sub}</div>
      </div>
      <Icon name="right" size={18} />
    </a>
  {/each}
</div>

<div class="card stack" style="margin-top:16px">
  {#if !single}<div class="row"><span style="flex:1">Show amounts in</span><CurrencyToggle /></div>{/if}
  <div class="row"><span style="flex:1">Count costs</span><BasisToggle /></div>
</div>

<style>
  .item {
    color: var(--text);
  }
</style>
