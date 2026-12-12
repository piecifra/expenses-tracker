import { describe, expect, it } from 'vitest';
import {
  buildDumbbell,
  buildWaterfall,
  changeParts,
  daysInclusive,
  isIsoDate,
  isMonth,
  matchLength,
  normalizeCompareQuery,
  presetRange,
  previousYear,
  shiftDays,
} from './compare.js';

const TODAY = '2026-09-30';

describe('period helpers', () => {
  it('validates real ISO dates and months', () => {
    expect(isIsoDate('2026-09-30')).toBe(true);
    expect(isIsoDate('2026-02-29')).toBe(false);
    expect(isIsoDate('2024-02-29')).toBe(true);
    expect(isIsoDate('2026-9-30')).toBe(false);
    expect(isIsoDate('20260930')).toBe(false);
    expect(isMonth('2026-09')).toBe(true);
    expect(isMonth('2026-13')).toBe(false);
  });

  it('counts inclusive days and shifts ranges', () => {
    expect(daysInclusive('2026-09-01', '2026-09-30')).toBe(30);
    expect(daysInclusive('2026-09-01', '2026-09-01')).toBe(1);
    expect(daysInclusive('2026-10-02', '2026-10-01')).toBe(0);
    expect(daysInclusive('', '2026-10-01')).toBe(0);
    expect(shiftDays('2026-09-30', 1)).toBe('2026-10-01');
    expect(shiftDays('2026-09-30', -29)).toBe('2026-09-01');
    expect(matchLength('2026-09-01', '2026-09-30', '2026-10-01')).toBe('2026-10-30');
    expect(matchLength('2026-09-01', '2026-09-30', '')).toBe('');
  });

  it('uses the same dates the previous year, including leap day', () => {
    expect(previousYear('2026-09-30')).toBe('2025-09-30');
    expect(previousYear('2024-02-29')).toBe('2023-02-28');
  });

  it('builds presets with equal-length preceding periods', () => {
    expect(presetRange('month', TODAY)).toEqual({ mode: 'month', a: '2026-09', b: '2026-08' });
    expect(presetRange('30d', TODAY)).toEqual({
      mode: 'custom',
      a_start: '2026-09-01',
      a_end: '2026-09-30',
      b_start: '2026-08-02',
      b_end: '2026-08-31',
    });
    expect(presetRange('90d', TODAY)).toEqual({
      mode: 'custom',
      a_start: '2026-07-03',
      a_end: '2026-09-30',
      b_start: '2026-04-04',
      b_end: '2026-07-02',
    });
  });
});

describe('normalizeCompareQuery', () => {
  it('defaults to this month vs last month', () => {
    const sel = normalizeCompareQuery({}, TODAY);
    expect(sel).toMatchObject({
      mode: 'month',
      valid: true,
      aMonth: '2026-09',
      bMonth: '2026-08',
      aStart: '2026-09-01',
      aEnd: '2026-09-30',
      bStart: '2026-08-01',
      bEnd: '2026-08-31',
      daysA: 30,
      daysB: 31,
    });
  });

  it('rejects missing and reversed custom bounds with readable messages', () => {
    const missing = normalizeCompareQuery({ mode: 'custom' }, TODAY);
    expect(missing.valid).toBe(false);
    expect(missing.errors).toContain('Period A start is required.');
    expect(missing.errors).toContain('Period B end is required.');

    const reversed = normalizeCompareQuery(
      { mode: 'custom', a_start: '2026-09-30', a_end: '2026-09-01', b_start: '2026-10-01', b_end: '2026-10-31' },
      TODAY,
    );
    expect(reversed.valid).toBe(false);
    expect(reversed.errors).toContain('Period A start must be on or before its end.');

    const bad = normalizeCompareQuery({ mode: 'month', a: '2026-13', b: '2026-09' }, TODAY);
    expect(bad.valid).toBe(false);
    expect(bad.errors[0]).toMatch(/Period A/);
  });

  it('derives the same dates last year in yoy mode', () => {
    const sel = normalizeCompareQuery({ mode: 'yoy', a_start: '2026-09-01', a_end: '2026-09-30' }, TODAY);
    expect(sel).toMatchObject({
      valid: true,
      bStart: '2025-09-01',
      bEnd: '2025-09-30',
      daysA: 30,
      daysB: 30,
    });
  });

  it('reads exclusions from the URL', () => {
    const sel = normalizeCompareQuery({ excl_travel: '1', excl_rent: 'true' }, TODAY);
    expect(sel.exclTravel).toBe(true);
    expect(sel.exclRent).toBe(true);
  });
});

describe('changeParts', () => {
  it('computes absolute and percentage change with zero-safe percentages', () => {
    expect(changeParts(100, 125)).toEqual({ diff: 25, pct: 25 });
    expect(changeParts(100, 75)).toEqual({ diff: -25, pct: -25 });
    expect(changeParts(0, 10)).toEqual({ diff: 10, pct: null });
  });

  it('keeps an unavailable side unknown instead of treating it as zero', () => {
    expect(changeParts(null, 10)).toEqual({ diff: null, pct: null });
    expect(changeParts(10, null)).toEqual({ diff: null, pct: null });
    expect(changeParts(undefined, 10)).toEqual({ diff: null, pct: null });
  });
});

describe('buildWaterfall', () => {
  const compare = {
    waterfall: {
      a_total: 100,
      b_total: 145,
      rounding: 0,
      steps: [
        { category_id: 1, name: 'Groceries', color: '#111', a: 60, b: 100, delta: 40 },
        { category_id: 2, name: 'Food', color: '#222', a: 40, b: 20, delta: -20 },
        { category_id: 3, name: 'B only', color: '#333', a: 0, b: 50, delta: 50 },
        { category_id: 4, name: 'A only', color: '#444', a: 25, b: 0, delta: -25 },
        { category_id: 5, name: 'Flat', color: '#555', a: 10, b: 10, delta: 0 },
      ],
    },
  };

  it('reconciles exactly and keeps one-sided/negative categories', () => {
    const wf = buildWaterfall(compare);
    expect(wf.reconciled).toBe(true);
    expect(wf.flat).toBe(1);
    expect(wf.bars.map((b) => b.key)).toEqual(['a', 'cat-1', 'cat-2', 'cat-3', 'cat-4', 'b']);
    const down = wf.bars.find((b) => b.key === 'cat-2');
    expect(down).toMatchObject({ direction: 'down', start: 120, end: 140, value: 20 });
    const oneSided = wf.bars.find((b) => b.key === 'cat-3');
    expect(oneSided).toMatchObject({ a: 0, b: 50, direction: 'up' });
    const cents =
      Math.round(wf.aTotal * 100) +
      wf.bars
        .filter((b) => b.kind === 'delta' || b.kind === 'residual')
        .reduce((n, b) => n + Math.round(b.delta * 100), 0);
    expect(cents).toBe(Math.round(wf.bTotal * 100));
  });

  it('shows an explicit rounding residual only when it is non-zero', () => {
    const wf = buildWaterfall({
      waterfall: {
        a_total: 10,
        b_total: 10.02,
        rounding: 0.01,
        steps: [{ category_id: 1, name: 'One', color: '#111', a: 10, b: 10.01, delta: 0.01 }],
      },
    });
    expect(wf.reconciled).toBe(true);
    expect(wf.bars.map((b) => b.kind)).toEqual(['total', 'delta', 'residual', 'total']);
    expect(wf.bars.find((b) => b.kind === 'residual')).toMatchObject({ delta: 0.01, value: 0.01 });
    expect(buildWaterfall(compare).bars.some((b) => b.kind === 'residual')).toBe(false);
  });

  it('does not plot unavailable totals or steps as zero', () => {
    const wf = buildWaterfall({
      waterfall: {
        a_total: null,
        b_total: null,
        rounding: null,
        steps: [{ category_id: 1, name: 'Unknown', color: '#111', a: null, b: null, delta: null }],
      },
    });
    expect(wf.aTotal).toBeNull();
    expect(wf.bTotal).toBeNull();
    expect(wf.reconciled).toBe(false);
    expect(wf.bars).toHaveLength(2); // the unknown step is omitted, not drawn as 0
    expect(wf.bars.every((b) => b.value === null)).toBe(true);
  });
});

describe('buildDumbbell', () => {
  const categories = [
    { category_id: 1, name: 'Groceries', color: '#111', a: 100, b: 60, delta: -40 },
    { category_id: 2, name: 'B only', color: '#222', a: 0, b: 50, delta: 50 },
    { category_id: 3, name: 'Flat', color: '#333', a: 10, b: 10, delta: 0 },
  ];

  it('sorts all categories by absolute change for the table', () => {
    const db = buildDumbbell(categories);
    expect(db.rows.map((r) => r.name)).toEqual(['B only', 'Groceries', 'Flat']);
    expect(db.chartRows).toHaveLength(3);
    expect(db.other).toBeNull();
  });

  it('adds a non-drillable Other tail for small screens without dropping table rows', () => {
    const db = buildDumbbell(categories, { limit: 2 });
    expect(db.chartRows.map((r) => r.name)).toEqual(['B only', 'Groceries', 'Other']);
    expect(db.other).toMatchObject({ category_id: null, name: 'Other', a: 10, b: 10, count: 1 });
    expect(db.rows).toHaveLength(3);
  });

  it('keeps unavailable rows in the table but out of the chart', () => {
    const db = buildDumbbell([
      ...categories,
      { category_id: 9, name: 'Unknown', color: '#999', a: null, b: null, delta: null },
    ]);
    expect(db.rows).toHaveLength(4);
    expect(db.rows[db.rows.length - 1]).toMatchObject({ name: 'Unknown', absDelta: null });
    expect(db.chartRows.map((r) => r.name)).not.toContain('Unknown');
  });
});
