<script>
  import { onMount } from 'svelte';

  let { option, height = 280, onclick = null, label = '' } = $props();
  let el;
  let chart = null;
  let echarts = null;
  const dark = window.matchMedia('(prefers-color-scheme: dark)');
  // Canvas needs a real font list: "inherit" is ignored and the text falls back to whatever font was drawn before.
  const FONT = getComputedStyle(document.body).fontFamily || 'sans-serif';

  function init() {
    if (!echarts || !el) return;
    chart?.dispose();
    chart = echarts.init(el, dark.matches ? 'dark' : null, { renderer: 'canvas' });
    if (onclick) chart.on('click', (p) => onclick(p));
    apply();
  }

  function apply() {
    if (!chart || !option) return;
    const opt = $state.snapshot(option);
    opt.backgroundColor = 'transparent';
    opt.textStyle = { fontFamily: FONT, fontSize: 12, ...(opt.textStyle || {}) };
    chart.setOption(opt, true);
  }

  onMount(() => {
    let alive = true;
    import('../lib/echarts.js').then((m) => {
      if (!alive) return;
      echarts = m.echarts;
      init();
    });
    const ro = new ResizeObserver(() => chart?.resize());
    ro.observe(el);
    const onTheme = () => init();
    dark.addEventListener('change', onTheme);
    return () => {
      alive = false;
      ro.disconnect();
      dark.removeEventListener('change', onTheme);
      chart?.dispose();
    };
  });

  $effect(() => {
    option; // re-render when the option changes
    apply();
  });
</script>

<div
  bind:this={el}
  style="width:100%;height:{height}px"
  role={label ? 'img' : undefined}
  aria-label={label || undefined}
></div>
