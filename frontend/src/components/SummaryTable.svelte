<script>
  // The sheet-style key figures: one row per group (all, essential, …), amounts with their currency.
  // columns: [{ label, hint? }]
  // rows: [{ label, what?, color?, main?, share? (0-100), noBar?, values: [number | { diff, pct } | null] }]
  //   a value { diff, pct } is shown as a change (+/−, coloured, with the percentage).
  import { fmt } from '../lib/format.js';
  import { app } from '../lib/state.svelte.js';

  let { columns = [], rows = [], showShare = true, digits = 2, foot = null } = $props();

  const pctText = (p) => (p === null || p === undefined ? '' : `${p < 10 && p > 0 ? p.toFixed(1) : Math.round(p)}%`);
  const signed = (v, d) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${fmt(Math.abs(v), d)}`;
</script>

<div class="sum-wrap">
  <table class="sum">
    <thead>
      <tr>
        <th></th>
        {#each columns as c}<th class="right" title={c.hint || null}>{c.label}</th>{/each}
        {#if showShare && !app.isMobile}<th class="right">Share</th>{/if}
      </tr>
    </thead>
    <tbody>
      {#each rows as r (r.label)}
        <tr class:main={r.main}>
          <td class="lbl">
            <div class="name">
              {#if r.color}<span class="dot" style="--c:{r.color}"></span>{/if}<span>{r.label}</span>
            </div>
            {#if r.what}<div class="what">{r.what}</div>{/if}
            {#if showShare && app.isMobile && r.share != null && !r.main}<div class="what">
                {pctText(r.share)} of all expenses
              </div>{/if}
          </td>
          {#each r.values as v}
            <td class="num right val">
              {#if v === null || v === undefined}
                <span class="muted">–</span>
              {:else if typeof v === 'object'}
                <span class:up={v.diff > 0.5} class:down={v.diff < -0.5}>
                  {signed(v.diff, 0)}<span class="u">{app.ccy}</span>
                </span><span class="pct">
                  {v.pct === null || v.pct === undefined
                    ? ''
                    : `${v.pct > 0 ? '+' : v.pct < 0 ? '−' : ''}${Math.abs(Math.round(v.pct))}%`}
                </span>
              {:else}
                {fmt(v, app.isMobile ? 0 : digits)}<span class="u">{app.ccy}</span>
              {/if}
            </td>
          {/each}
          {#if showShare && !app.isMobile}
            <td class="right share">
              {#if r.share != null && !r.main}
                <div class="share-in">
                  {#if !r.noBar}<div class="bar">
                      <span style="width:{Math.min(100, r.share)}%;background:{r.color || 'var(--accent)'}"></span>
                    </div>{/if}<span class="num">{pctText(r.share)}</span>
                </div>
              {/if}
            </td>
          {/if}
        </tr>
      {/each}
    </tbody>
  </table>
  {#if foot}<div class="foot">{@render foot()}</div>{/if}
</div>

<style>
  .sum-wrap {
    overflow-x: auto;
  }
  .sum {
    width: 100%;
    border-collapse: collapse;
    font-size: 14.5px;
  }
  .sum th {
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
    text-align: left;
    padding: 0 10px 8px;
    white-space: nowrap;
  }
  .sum th.right,
  .sum td.right {
    text-align: right;
  }
  .sum td {
    padding: 10px;
    border-top: 1px solid var(--border);
    vertical-align: top;
  }
  .sum tr.main td {
    font-weight: 700;
    font-size: 16px;
    border-top: 0;
    background: var(--surface-2);
  }
  .sum tr.main td:first-child {
    border-radius: 10px 0 0 10px;
  }
  .sum tr.main td:last-child {
    border-radius: 0 10px 10px 0;
  }
  .sum tr.main + tr td {
    border-top: 0;
  }
  .lbl {
    width: 42%;
  }
  .name {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .what {
    font-size: 12px;
    font-weight: 400;
    color: var(--muted);
    margin-top: 2px;
    line-height: 1.3;
  }
  .val {
    white-space: nowrap;
  }
  .u {
    font-size: 0.78em;
    font-weight: 500;
    color: var(--muted);
    margin-left: 4px;
  }
  .pct {
    display: inline-block;
    min-width: 46px;
    font-size: 12px;
    font-weight: 500;
    color: var(--muted);
  }
  .up {
    color: var(--danger);
  }
  .down {
    color: var(--ok);
  }
  .share {
    width: 130px;
  }
  .share-in {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 8px;
  }
  .bar {
    width: 64px;
    height: 6px;
    border-radius: 99px;
    background: var(--surface-2);
    overflow: hidden;
  }
  .bar span {
    display: block;
    height: 100%;
    border-radius: 99px;
  }
  .share .num {
    font-size: 13px;
    color: var(--muted);
    min-width: 34px;
  }
  .foot {
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px solid var(--border);
    font-size: 12.5px;
    color: var(--muted);
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  :global(.mobile) .sum {
    font-size: 13.5px;
  }
  :global(.mobile) .sum td {
    padding: 9px 6px;
  }
  :global(.mobile) .sum tr.main td {
    font-size: 14.5px;
  }
  :global(.mobile) .lbl {
    width: auto;
  }
</style>
