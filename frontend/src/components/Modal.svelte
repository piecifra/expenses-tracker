<script>
  import Icon from './Icon.svelte';
  let { title = '', onclose, wide = false, children } = $props();

  function key(e) {
    if (e.key === 'Escape') onclose?.();
  }
</script>

<svelte:window onkeydown={key} />

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div class="backdrop" onclick={(e) => e.target === e.currentTarget && onclose?.()}>
  <div class="modal" class:wide role="dialog" aria-modal="true" aria-label={title}>
    <div class="modal-head">
      <h2>{title}</h2>
      <span class="spacer"></span>
      <button class="icon-btn" onclick={() => onclose?.()} aria-label="Close"><Icon name="x" /></button>
    </div>
    <div class="modal-body">{@render children?.()}</div>
  </div>
</div>
