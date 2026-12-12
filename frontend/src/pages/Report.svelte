<script>
  import { untrack } from 'svelte';
  import { api } from '../lib/api.js';
  import { app, toast } from '../lib/state.svelte.js';
  import { route, go } from '../lib/router.svelte.js';
  import { addMonths, todayIso } from '../lib/format.js';
  import MonthPicker from '../components/MonthPicker.svelte';

  const cur = todayIso().slice(0, 7);
  let month = $state(route.query.month || addMonths(cur, -1));
  let html = $state('');
  let status = $state.raw(null);
  let frame = $state(null);

  $effect(() => {
    const q = route.query.month;
    if (route.path !== '/report') return;
    untrack(() => {
      if (q && q !== month) month = q;
    });
  });
  $effect(() => {
    const m = month,
      ccy = app.ccy;
    untrack(() => {
      if (route.path === '/report' && route.query.month !== m) go('/report', { month: m }, { replace: true });
    });
    html = '';
    api('/report', { params: { month: m, ccy } })
      .then((r) => (html = r))
      .catch((e) => toast(e.message, 'err'));
  });
  $effect(() => {
    api('/report/status')
      .then((r) => (status = r))
      .catch(() => {});
  });

  async function send() {
    try {
      const r = await api('/report/send', { method: 'POST', params: { month } });
      toast(`Sent to ${r.to}`);
    } catch (e) {
      toast(e.message, 'err');
    }
  }
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Monthly report</h1>{/if}
  <MonthPicker bind:month max={cur} />
  <span class="spacer"></span>
  <button class="btn" onclick={() => frame?.contentWindow?.print()} disabled={!html}>Print / save as PDF</button>
  {#if status?.email_configured}<button class="btn" onclick={send}>E-mail it</button>{/if}
</div>
{#if status && !status.email_configured}
  <p class="small muted" style="margin:-6px 0 10px">
    A report for last month is saved on the NAS on the 1st of each month (data/reports). To also get it by e-mail, add
    the SMTP settings to .env (see README).
  </p>
{/if}
<div class="card" style="padding:0;overflow:hidden">
  {#if html}
    <iframe bind:this={frame} srcdoc={html} title="Monthly report" class="report"></iframe>
  {:else}
    <div class="loading">Loading…</div>
  {/if}
</div>

<style>
  .report {
    width: 100%;
    height: calc(100vh - 170px);
    min-height: 600px;
    border: 0;
    background: #fff;
  }
</style>
