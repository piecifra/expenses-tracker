import { describe, expect, it } from 'vitest';
import {
  MAX_NAME_LENGTH,
  MAX_VIEWS,
  applyView,
  buildView,
  captureState,
  formatSkipped,
  normaliseView,
  parseIds,
  toSavedViewPayload,
  validateViewName,
  viewCapError,
} from './saved-views.js';

const meta = {
  categories: [
    { id: 1, name: 'Groceries' },
    { id: 2, name: 'Travel' },
  ],
  payment_methods: [
    { id: 7, name: 'Cash' },
    { id: 8, name: 'Card' },
  ],
  trips: [{ id: 42, name: 'Italy' }],
};

describe('saved view serialisation', () => {
  it('captures concrete filters, search, sort/direction and grouping', () => {
    const state = captureState({
      filters: {
        start: '2026-01-01',
        end: '2026-12-31',
        category_id: '2',
        payment_method_id: '8',
        trip_id: '42',
        no_payment_method: 'true',
        ids: '3, 1,4',
        home_trip: 'true',
        country: 'IT',
        q: 'ignored here',
      },
      search: 'groceries',
      sort: 'amount',
      dir: 'asc',
      groupTrips: true,
    });
    expect(buildView('  Italy 2026  ', state)).toEqual({
      name: 'Italy 2026',
      filters: {
        start: '2026-01-01',
        end: '2026-12-31',
        category_id: 2,
        payment_method_id: 8,
        trip_id: 42,
        no_payment_method: true,
        ids: [3, 1, 4],
        home_trip: true,
        country: 'IT',
      },
      search: 'groceries',
      sort: 'amount',
      dir: 'asc',
      group_trips: true,
    });
  });

  it('serialises empty URL values as null/false and drops invalid ids', () => {
    const view = buildView('Empty', {
      filters: { start: '', category_id: '', ids: '1,nope,2,2', no_payment_method: '', home_trip: '' },
      search: '',
      sort: 'not-a-sort',
      dir: 'DESC',
      groupTrips: false,
    });
    expect(view.filters).toEqual({
      start: null,
      end: null,
      category_id: null,
      payment_method_id: null,
      trip_id: null,
      no_payment_method: false,
      ids: [1, 2],
      home_trip: false,
      country: null,
    });
    expect(view.search).toBeNull();
    expect(view.sort).toBe('date');
    expect(view.dir).toBe('desc');
    expect(view.group_trips).toBe(false);
  });

  it('normalises the flat compatibility shape and re-emits canonical JSON', () => {
    const flat = {
      name: 'Flat',
      start: '2026-02-01',
      end: '2026-02-28',
      category_id: '4',
      no_payment_method: 'true',
      ids: '5,6',
      home_trip: '',
      country: 'FR',
      q: 'bakery',
      sort: 'name',
      dir: 'asc',
      group_trips: false,
    };
    const view = normaliseView(flat);
    expect(view).toMatchObject({
      name: 'Flat',
      search: 'bakery',
      sort: 'name',
      dir: 'asc',
      group_trips: false,
      filters: {
        start: '2026-02-01',
        end: '2026-02-28',
        category_id: '4',
        no_payment_method: true,
        ids: [5, 6],
        home_trip: false,
        country: 'FR',
      },
    });
    expect(toSavedViewPayload(flat)).toEqual({
      name: 'Flat',
      filters: {
        start: '2026-02-01',
        end: '2026-02-28',
        category_id: 4,
        payment_method_id: null,
        trip_id: null,
        no_payment_method: true,
        ids: [5, 6],
        home_trip: false,
        country: 'FR',
      },
      search: 'bakery',
      sort: 'name',
      dir: 'asc',
      group_trips: false,
    });
  });

  it('parses ids from arrays and strings, de-duplicating and bounding them', () => {
    expect(parseIds('10, 11,10,nope')).toEqual([10, 11]);
    expect(parseIds([3, '4', 0, -1])).toEqual([3, 4]);
  });
});

describe('applying saved views', () => {
  const view = buildView('Italy', {
    filters: {
      start: '2026-01-01',
      end: '2026-12-31',
      category_id: '2',
      payment_method_id: '8',
      trip_id: '42',
      no_payment_method: true,
      ids: '3,1,4',
      home_trip: true,
      country: 'IT',
    },
    search: 'groceries',
    sort: 'amount',
    dir: 'asc',
    groupTrips: true,
  });

  it('restores every field when all references still exist', () => {
    const applied = applyView(view, meta);
    expect(applied.skipped).toEqual([]);
    expect(applied.filters).toMatchObject({
      start: '2026-01-01',
      end: '2026-12-31',
      category_id: '2',
      payment_method_id: '8',
      trip_id: '42',
      no_payment_method: true,
      ids: [3, 1, 4],
      home_trip: true,
      country: 'IT',
    });
    expect(applied).toMatchObject({ search: 'groceries', sort: 'amount', dir: 'asc', groupTrips: true });
  });

  it('skips only stale references and still applies the remaining state', () => {
    const applied = applyView(view, {
      categories: [{ id: 2, name: 'Travel' }],
      payment_methods: [],
      trips: [],
    });
    expect(applied.skipped).toEqual([
      { key: 'payment_method_id', id: '8', label: 'payment method' },
      { key: 'trip_id', id: '42', label: 'trip' },
    ]);
    expect(applied.filters.category_id).toBe('2');
    expect(applied.filters.payment_method_id).toBe('');
    expect(applied.filters.trip_id).toBe('');
    expect(applied.filters.country).toBe('IT');
    expect(applied.search).toBe('groceries');
    const notice = formatSkipped(applied.skipped);
    expect(notice).toContain('payment method #8');
    expect(notice).toContain('trip #42');
    expect(notice).toContain('rest of the view was applied');
    expect(formatSkipped([])).toBe('');
  });
});

describe('saved view names and cap', () => {
  const views = [{ name: 'Italy' }, { name: 'France' }];

  it('requires a non-blank name of at most 40 characters', () => {
    expect(validateViewName('   ', views)).toBe('Enter a name for this view.');
    expect(validateViewName('x'.repeat(MAX_NAME_LENGTH + 1), views)).toContain('at most 40');
    expect(validateViewName('  Italy  ', views)).toContain('already exists');
    expect(validateViewName(' italy ', views)).toContain('already exists');
    expect(validateViewName('Italy', views, 0)).toBe('');
    expect(validateViewName('Spain', views)).toBe('');
  });

  it('rejects the 21st view with a readable cap error', () => {
    expect(viewCapError(views)).toBe('');
    expect(viewCapError(Array.from({ length: MAX_VIEWS }, (_, i) => ({ name: `V${i}` })))).toContain(
      'at most 20 views',
    );
  });
});
