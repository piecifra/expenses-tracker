<script>
  // label: what the number is; unit: shown small next to the value (e.g. the currency code); hint: hover text with the details.
  let { label, value, unit = '', sub = '', big = false, tone = '', hint = '', wide = false } = $props();
</script>

<div class="card kpi" class:big class:wide title={hint || null}>
  <div class="label">{label}</div>
  <div class="value {tone}">
    {value}{#if unit}<span class="unit">{unit}</span>{/if}
  </div>
  {#if sub}<div class="sub">{sub}</div>{/if}
</div>

<style>
  .unit {
    font-size: 0.55em;
    font-weight: 600;
    color: var(--muted);
    margin-left: 5px;
    letter-spacing: 0.02em;
  }
  :global(.mobile) .wide {
    grid-column: span 2;
  }
</style>
