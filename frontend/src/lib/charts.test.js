import { describe, expect, it } from 'vitest';
import { stackedMonthly } from './charts.js';

function months(n) {
  return Array.from({ length: n }, (_, i) => {
    const year = 2024 + Math.floor(i / 12);
    const month = String((i % 12) + 1).padStart(2, '0');
    return `${year}-${month}`;
  });
}

describe('long-range chart windows', () => {
  it('opens with the full selected period visible', () => {
    const m = months(18);
    const option = stackedMonthly(m, { Food: m.map(() => 100) });
    expect(option.dataZoom[0]).toMatchObject({ type: 'slider', startValue: 0 });
  });

  it('does not add a zoom slider for a year or less', () => {
    const m = months(12);
    const option = stackedMonthly(m, { Food: m.map(() => 100) });
    expect(option.dataZoom).toEqual([]);
  });
});
