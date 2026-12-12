// Q2 Compare: pure period/selection helpers and chart-data mapping.
//
// Financial values always come from /api/stats/compare (the canonical stats layer).
// This module only validates the URL selection, derives day counts and turns the
// API payload into chart geometry; it never recomputes spending.
import { addMonths, monthEnd, todayIso } from './format.js';

export const COMPARE_MODES = ['month', 'custom', 'yoy'];
const pad = (n) => String(n).padStart(2, '0');

export function isMonth(value) {
  if (!/^\d{4}-\d{2}$/.test(value || '')) return false;
  const m = Number(value.slice(5, 7));
  return m >= 1 && m <= 12;
}

export function isIsoDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value || '')) return false;
  const [y, m, d] = value.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

export function monthStartOf(month) {
  return `${month}-01`;
}

/** Inclusive calendar-day count; 0 for missing/invalid/reversed bounds. */
export function daysInclusive(start, end) {
  if (!isIsoDate(start) || !isIsoDate(end) || start > end) return 0;
  const [ay, am, ad] = start.split('-').map(Number);
  const [by, bm, bd] = end.split('-').map(Number);
  const a = Date.UTC(ay, am - 1, ad);
  const b = Date.UTC(by, bm - 1, bd);
  return Math.round((b - a) / 86400000) + 1;
}

export function shiftDays(iso, days) {
  if (!isIsoDate(iso)) return '';
  const [y, m, d] = iso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return `${dt.getUTCFullYear()}-${pad(dt.getUTCMonth() + 1)}-${pad(dt.getUTCDate())}`;
}

/** Same calendar date a year earlier; 29 Feb falls back to 28 Feb. */
export function previousYear(iso) {
  if (!isIsoDate(iso)) return '';
  const [y, m, d] = iso.split('-').map(Number);
  const lastDay = new Date(Date.UTC(y - 1, m, 0)).getUTCDate();
  return `${y - 1}-${pad(m)}-${pad(Math.min(d, lastDay))}`;
}

export function previousYearRange(start, end) {
  return { start: previousYear(start), end: previousYear(end) };
}

/** End date for a range starting at `otherStart` with the same inclusive length as start..end. */
export function matchLength(start, end, otherStart) {
  const days = daysInclusive(start, end);
  return days && isIsoDate(otherStart) ? shiftDays(otherStart, days - 1) : '';
}

function boundError(label, value) {
  if (!value) return `${label} is required.`;
  if (!isIsoDate(value)) return `${label} must be a real date (YYYY-MM-DD).`;
  return '';
}

/**
 * Turn the Compare URL query into a validated selection.  The URL is the source
 * of truth so a comparison can be linked/bookmarked.
 *
 * month mode: ?a=YYYY-MM&b=YYYY-MM (defaults to this month vs last month)
 * custom mode: ?a_start&a_end&b_start&b_end (all required)
 * yoy mode: ?a_start&a_end (B is the same dates the previous year)
 */
export function normalizeCompareQuery(q = {}, today = todayIso()) {
  const current = today.slice(0, 7);
  const mode = COMPARE_MODES.includes(q.mode) ? q.mode : 'month';
  const exclTravel = q.excl_travel === '1' || q.excl_travel === 'true';
  const exclRent = q.excl_rent === '1' || q.excl_rent === 'true';
  const base = { mode, exclTravel, exclRent, errors: [] };

  if (mode === 'month') {
    const a = q.a || current;
    const b = q.b || addMonths(a, -1);
    const errors = [];
    if (!isMonth(a)) errors.push('Period A must be a real month (YYYY-MM).');
    if (!isMonth(b)) errors.push('Period B must be a real month (YYYY-MM).');
    if (errors.length) return { ...base, aMonth: a, bMonth: b, errors, valid: false };
    const aStart = monthStartOf(a);
    const aEnd = monthEnd(a);
    const bStart = monthStartOf(b);
    const bEnd = monthEnd(b);
    return {
      ...base,
      aMonth: a,
      bMonth: b,
      aStart,
      aEnd,
      bStart,
      bEnd,
      daysA: daysInclusive(aStart, aEnd),
      daysB: daysInclusive(bStart, bEnd),
      valid: true,
    };
  }

  if (mode === 'yoy') {
    const aStart = q.a_start || '';
    const aEnd = q.a_end || '';
    const errors = [boundError('Period A start', aStart), boundError('Period A end', aEnd)].filter(Boolean);
    if (!errors.length && aStart > aEnd) errors.push('Period A start must be on or before its end.');
    if (errors.length) return { ...base, aStart, aEnd, bStart: '', bEnd: '', errors, valid: false };
    const { start: bStart, end: bEnd } = previousYearRange(aStart, aEnd);
    return {
      ...base,
      aStart,
      aEnd,
      bStart,
      bEnd,
      daysA: daysInclusive(aStart, aEnd),
      daysB: daysInclusive(bStart, bEnd),
      valid: true,
    };
  }

  const aStart = q.a_start || '';
  const aEnd = q.a_end || '';
  const bStart = q.b_start || '';
  const bEnd = q.b_end || '';
  const errors = [
    boundError('Period A start', aStart),
    boundError('Period A end', aEnd),
    boundError('Period B start', bStart),
    boundError('Period B end', bEnd),
  ].filter(Boolean);
  if (!errors.length && aStart > aEnd) errors.push('Period A start must be on or before its end.');
  if (!errors.length && bStart > bEnd) errors.push('Period B start must be on or before its end.');
  if (errors.length) return { ...base, aStart, aEnd, bStart, bEnd, errors, valid: false };
  return {
    ...base,
    aStart,
    aEnd,
    bStart,
    bEnd,
    daysA: daysInclusive(aStart, aEnd),
    daysB: daysInclusive(bStart, bEnd),
    valid: true,
  };
}

/** Query params for a concrete selection (used by presets and mode switches). */
export function selectionParams(sel) {
  if (sel.mode === 'month') return { mode: 'month', a: sel.aMonth, b: sel.bMonth };
  if (sel.mode === 'yoy') return { mode: 'yoy', a_start: sel.aStart, a_end: sel.aEnd };
  return {
    mode: 'custom',
    a_start: sel.aStart,
    a_end: sel.aEnd,
    b_start: sel.bStart,
    b_end: sel.bEnd,
  };
}

export function presetRange(preset, today = todayIso()) {
  if (preset === 'month') {
    const a = today.slice(0, 7);
    return { mode: 'month', a, b: addMonths(a, -1) };
  }
  const days = preset === '90d' ? 90 : 30;
  const aEnd = today;
  const aStart = shiftDays(today, -(days - 1));
  const bEnd = shiftDays(aStart, -1);
  const bStart = shiftDays(bEnd, -(days - 1));
  return { mode: 'custom', a_start: aStart, a_end: aEnd, b_start: bStart, b_end: bEnd };
}

const numberOrNull = (v) =>
  v === null || v === undefined || Number.isNaN(Number(v)) ? null : Number(v);

export function changeParts(a, b) {
  const from = numberOrNull(a);
  const to = numberOrNull(b);
  // A missing conversion is unknown, never a zero in the comparison.
  if (from === null || to === null) return { diff: null, pct: null };
  const diff = Math.round((to - from) * 100) / 100;
  const pct = from ? Math.round(((to - from) / Math.abs(from)) * 1000) / 10 : null;
  return { diff, pct };
}

/**
 * Waterfall geometry in integer cents: A total -> category deltas -> residual -> B total.
 * Zero-delta categories are omitted from the chart (they cannot move the bridge) but
 * stay in the dumbbell table.  The returned `reconciled` flag is the exact check.
 */
export function buildWaterfall(compare) {
  const wf = compare?.waterfall ?? {};
  const aTotal = numberOrNull(wf.a_total);
  const bTotal = numberOrNull(wf.b_total);
  const rounding = numberOrNull(wf.rounding);
  const bars = [];
  let running = aTotal === null ? null : Math.round(aTotal * 100);
  bars.push({
    key: 'a',
    name: 'Period A',
    kind: 'total',
    start: running === null ? null : 0,
    end: running === null ? null : running / 100,
    value: running === null ? null : running / 100,
    delta: 0,
    categoryId: null,
  });
  let flat = 0;
  for (const step of wf.steps ?? []) {
    const stepDelta = numberOrNull(step.delta);
    // Unknown values stay unknown instead of becoming a zero-height bar.
    if (stepDelta === null) continue;
    const cents = Math.round(stepDelta * 100);
    if (!cents) {
      flat += 1;
      continue;
    }
    const before = running;
    if (running !== null) running += cents;
    bars.push({
      key: `cat-${step.category_id}`,
      name: step.name,
      kind: 'delta',
      categoryId: step.category_id,
      color: step.color,
      a: numberOrNull(step.a),
      b: numberOrNull(step.b),
      direction: cents > 0 ? 'up' : 'down',
      delta: cents / 100,
      start: before === null || running === null ? null : Math.min(before, running) / 100,
      end: before === null || running === null ? null : Math.max(before, running) / 100,
      value: before === null || running === null ? null : Math.abs(cents) / 100,
    });
  }
  if (rounding !== null) {
    const residual = Math.round(rounding * 100);
    if (residual) {
      const before = running;
      if (running !== null) running += residual;
      bars.push({
        key: 'rounding',
        name: 'Rounding',
        kind: 'residual',
        categoryId: null,
        direction: residual > 0 ? 'up' : 'down',
        delta: residual / 100,
        start: before === null || running === null ? null : Math.min(before, running) / 100,
        end: before === null || running === null ? null : Math.max(before, running) / 100,
        value: before === null || running === null ? null : Math.abs(residual) / 100,
      });
    }
  }
  bars.push({
    key: 'b',
    name: 'Period B',
    kind: 'total',
    start: bTotal === null || running === null ? null : 0,
    end: bTotal === null || running === null ? null : running / 100,
    value: bTotal === null || running === null ? null : running / 100,
    delta: 0,
    categoryId: null,
  });
  return {
    bars,
    flat,
    aTotal,
    bTotal,
    rounding,
    reconciled: running !== null && bTotal !== null && running === Math.round(bTotal * 100),
  };
}

/**
 * Dumbbell rows: all categories sorted by absolute change for the table; a
 * chart-sized slice with a non-drillable "Other" for small screens.
 */
export function buildDumbbell(categories, { limit = null } = {}) {
  const rows = (categories ?? [])
    .map((c) => {
      const delta = numberOrNull(c.delta);
      return { ...c, delta, absDelta: delta === null ? null : Math.abs(delta) };
    })
    .sort((a, b) => {
      // Unknown changes sort after real ones instead of masquerading as 0.
      if (a.absDelta === null && b.absDelta === null) return a.name.localeCompare(b.name);
      if (a.absDelta === null) return 1;
      if (b.absDelta === null) return -1;
      return b.absDelta - a.absDelta || a.name.localeCompare(b.name);
    });
  // Charts only get rows with both values: an unavailable amount must not be
  // drawn as a point at zero.  The full table keeps every row.
  let chartRows = rows.filter((r) => numberOrNull(r.a) !== null && numberOrNull(r.b) !== null);
  let other = null;
  if (limit && chartRows.length > limit) {
    const tail = chartRows.slice(limit);
    const sum = (key) => {
      const values = tail.map((r) => numberOrNull(r[key])).filter((v) => v !== null);
      return values.length ? Math.round(values.reduce((acc, v) => acc + v, 0) * 100) / 100 : null;
    };
    const a = sum('a');
    const b = sum('b');
    const delta = a === null || b === null ? null : Math.round((b - a) * 100) / 100;
    other = {
      id: null,
      category_id: null,
      name: 'Other',
      color: '#b2bec3',
      a,
      b,
      delta,
      absDelta: delta === null ? null : Math.abs(delta),
      isOther: true,
      count: tail.length,
    };
    chartRows = [...chartRows.slice(0, limit), other];
  }
  return { rows, chartRows, other };
}
