<script>
  // Accessible subtab bar.  Adding a future section only means adding a tab
  // entry and its panel; the URL/selection contract stays the same.
  let { tabs = [], active = '', onSelect = () => {}, label = 'Sections', idBase = 'subtabs' } = $props();

  function move(e, from, delta) {
    const els = e.currentTarget.parentElement.querySelectorAll('[role="tab"]');
    const next = (from + delta + els.length) % els.length;
    els[next].focus();
    onSelect(tabs[next].id);
  }
  function onKeydown(e, i) {
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      move(e, i, 1);
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      move(e, i, -1);
    } else if (e.key === 'Home') {
      e.preventDefault();
      move(e, i, -i);
    } else if (e.key === 'End') {
      e.preventDefault();
      move(e, i, tabs.length - 1 - i);
    }
  }
</script>

<div class="tabs" role="tablist" aria-label={label}>
  {#each tabs as t, i (t.id)}
    <button
      type="button"
      role="tab"
      id={`${idBase}-tab-${t.id}`}
      aria-selected={active === t.id}
      aria-controls={`${idBase}-panel-${t.id}`}
      tabindex={active === t.id ? 0 : -1}
      class:on={active === t.id}
      onclick={() => onSelect(t.id)}
      onkeydown={(e) => onKeydown(e, i)}
    >
      {t.label}
    </button>
  {/each}
</div>
