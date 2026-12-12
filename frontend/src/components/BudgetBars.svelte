<script>
  import { fmt } from '../lib/format.js';
  import FxUnavailable from './FxUnavailable.svelte';
  // pace: share of the month already gone (0-1), shown as a tick on each bar; null for past months.
  let { total = null, items = [], pace = null } = $props();

  const unavailable = (b) =>
    ['budget', 'spent', 'left', 'projection'].some((f) => b?.[`${f}_unavailable`] === true);
  const statusText = (b) =>
    b.status === 'over'
      ? `over by ${fmt(b.spent - b.budget, 0)}`
      : b.status === 'risk'
        ? `heading to ${fmt(b.projection, 0)}`
        : `${fmt(b.left, 0)} left`;
</script>

{#snippet bar(b, label, color, big)}
  <div class="b-row" class:big>
    <div class="b-head">
      <span class="name">
        {#if color}<span class="dot" style="--c:{color}"></span>{/if}{label}
      </span>
      <span class="num small">
        <b>{fmt(b.spent, 0)}</b> / {fmt(b.budget, 0)}
        {#if unavailable(b)}<FxUnavailable variant="badge" />{/if}
      </span>
    </div>
    <div class="b-track">
      <div class="b-fill {b.status}" style="width:{unavailable(b) ? 0 : Math.min(100, b.pct ?? 0)}%"></div>
      {#if pace !== null}<div
          class="b-pace"
          style="left:{pace * 100}%"
          title="Where you'd be if spending evenly"
        ></div>{/if}
    </div>
    <div class="small b-status {b.status}">
      {#if unavailable(b)}<FxUnavailable variant="badge" />{:else}{statusText(b)}{/if}
    </div>
  </div>
{/snippet}

<div class="stack" style="gap:12px">
  {#if total}
    {@render bar(total, 'Whole month', null, true)}
  {/if}
  {#each items as b (b.category_id)}
    {@render bar(b, b.name, b.color, false)}
  {/each}
  {#if !total && !items.length}
    <div class="small muted">No budgets yet. <a href="#/budgets">Set budgets</a></div>
  {/if}
</div>

<style>
  .b-head {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    font-size: 14px;
  }
  .b-head .name {
    display: flex;
    align-items: center;
    gap: 7px;
  }
  .big .b-head {
    font-size: 15px;
    font-weight: 600;
  }
  .b-track {
    position: relative;
    height: 9px;
    background: var(--surface-2);
    border-radius: 99px;
    margin: 5px 0 3px;
    overflow: hidden;
  }
  .big .b-track {
    height: 12px;
  }
  .b-fill {
    height: 100%;
    border-radius: 99px;
    background: var(--ok);
  }
  .b-fill.risk {
    background: var(--warn);
  }
  .b-fill.over {
    background: var(--danger);
  }
  .b-pace {
    position: absolute;
    top: -2px;
    bottom: -2px;
    width: 2px;
    background: var(--text);
    opacity: 0.45;
  }
  .b-status {
    color: var(--muted);
  }
  .b-status.over {
    color: var(--danger);
  }
  .b-status.risk {
    color: var(--warn);
  }
</style>
