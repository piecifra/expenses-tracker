<script>
  import { fmt } from '../lib/format.js';
  let { items = [], onpick = null, showPrev = false } = $props();
  let max = $derived(Math.max(1, ...items.map((i) => i.value)));
</script>

<div class="bars">
  {#each items as it (it.name)}
    <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
    <div class="bar-row" style="--c:{it.color}" onclick={() => onpick?.(it)}>
      <div class="name"><span class="dot"></span>{it.name}</div>
      <div class="track"><div class="fill" style="width:{(100 * it.value) / max}%"></div></div>
      <div class="num right">
        {fmt(it.value)}
        {#if showPrev && it.prev}
          <span class="small muted"> · {fmt(it.prev, 0)}</span>
        {/if}
      </div>
    </div>
  {:else}
    <div class="empty small">Nothing yet</div>
  {/each}
</div>
