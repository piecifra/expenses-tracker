<script>
  import {
    app,
    setCcy,
    toggleCcy,
    isSingle,
    currencyConfig,
    enabledCurrencies,
  } from '../lib/state.svelte.js';
  let { compact = false } = $props();

  let config = $derived(currencyConfig());
  let enabled = $derived(enabledCurrencies());
  let single = $derived(isSingle());
  let primary = $derived(config?.primary ?? enabled[0]);
  let secondary = $derived(config?.mode === 'dual' ? config.secondary : (enabled[1] ?? null));
  let other = $derived(app.ccy === primary ? secondary : primary);
</script>

{#if !single && primary && secondary}
  {#if compact}
    <!-- one tap switches every total between the configured currencies -->
    <button
      class="ccy-btn"
      onclick={toggleCcy}
      title={`Show amounts in ${other}`}
      aria-label={`Switch currency: ${primary} ${secondary} (showing ${app.ccy})`}
    >
      <span class:on={app.ccy === primary}>{primary}</span>{' '}
      <span class:on={app.ccy === secondary}>{secondary}</span>
    </button>
  {:else}
    <div class="seg" role="group" aria-label="Show amounts in">
      <button
        class:on={app.ccy === primary}
        aria-pressed={app.ccy === primary}
        title={`Show amounts in ${primary}`}
        onclick={() => setCcy(primary)}
      >
        {primary}
      </button>
      <button
        class:on={app.ccy === secondary}
        aria-pressed={app.ccy === secondary}
        title={`Show amounts in ${secondary}`}
        onclick={() => setCcy(secondary)}
      >
        {secondary}
      </button>
    </div>
  {/if}
{/if}

<style>
  .ccy-btn {
    display: inline-flex;
    border: 1px solid var(--border);
    background: var(--surface-2);
    border-radius: 9px;
    padding: 2px;
    cursor: pointer;
  }
  .ccy-btn span {
    padding: 3px 7px;
    border-radius: 7px;
    font-size: 12px;
    font-weight: 650;
    color: var(--muted);
  }
  .ccy-btn span.on {
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.12);
  }
</style>