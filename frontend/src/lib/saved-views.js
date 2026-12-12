// Saved Expenses views (Q1): canonical payload (de)serialisation, name checks
// and apply-time handling of references whose category/trip/payment method has
// since been deleted. Views live server-side under the settings API.

export const MAX_VIEWS = 20;
export const MAX_NAME_LENGTH = 40;
export const MAX_IDS = 5000;
export const SORT_KEYS = ['date', 'name', 'amount', 'category', 'payment_method', 'trip', 'created'];
export const FILTER_KEYS = [
  'start',
  'end',
  'category_id',
  'payment_method_id',
  'trip_id',
  'no_payment_method',
  'ids',
  'home_trip',
  'country',
];

const trueish = (value) => value === true || value === 1 || value === '1' || value === 'true';
const idString = (value) => (value === null || value === undefined || value === '' ? '' : String(value));

export function emptyFilters() {
  return {
    start: '',
    end: '',
    category_id: '',
    payment_method_id: '',
    trip_id: '',
    no_payment_method: false,
    ids: [],
    home_trip: false,
    country: '',
  };
}

/** Accept both the comma-separated URL form and the API's integer list. */
export function parseIds(value) {
  const parts = Array.isArray(value) ? value : typeof value === 'string' ? value.split(',') : [];
  const ids = [];
  for (const part of parts) {
    const n = Number(typeof part === 'string' ? part.trim() : part);
    if (Number.isInteger(n) && n >= 1 && !ids.includes(n)) ids.push(n);
  }
  return ids.slice(0, MAX_IDS);
}

export function normaliseFilters(raw) {
  const source = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
  return {
    start: typeof source.start === 'string' ? source.start : '',
    end: typeof source.end === 'string' ? source.end : '',
    category_id: idString(source.category_id),
    payment_method_id: idString(source.payment_method_id),
    trip_id: idString(source.trip_id),
    no_payment_method: trueish(source.no_payment_method),
    ids: parseIds(source.ids),
    home_trip: trueish(source.home_trip),
    country: source.country === null || source.country === undefined ? '' : String(source.country),
  };
}

/**
 * Normalise either the canonical `{name, filters, search, sort, dir,
 * group_trips}` shape or the API's legacy flat shape into the UI model.
 */
export function normaliseView(raw) {
  const source = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
  const nested =
    source.filters && typeof source.filters === 'object' && !Array.isArray(source.filters) ? source.filters : null;
  const search = source.search ?? source.q ?? nested?.search ?? nested?.q ?? '';
  return {
    name: typeof source.name === 'string' ? source.name.trim() : '',
    filters: normaliseFilters(nested ?? source),
    search: search === null || search === undefined ? '' : String(search),
    sort: SORT_KEYS.includes(source.sort) ? source.sort : 'date',
    dir: source.dir === 'asc' ? 'asc' : 'desc',
    group_trips: source.group_trips === undefined ? false : trueish(source.group_trips),
  };
}

function positiveId(value) {
  if (value === '' || value === null || value === undefined) return null;
  const n = Number(value);
  return Number.isInteger(n) && n >= 1 ? n : null;
}

/**
 * Build the canonical API payload from the live Expenses state. Concrete
 * filters, search text, sort/direction and the trip-grouping preference are
 * captured; pagination and row selection are intentionally not.
 */
export function buildView(name, { filters, search = '', sort = 'date', dir = 'desc', groupTrips = false } = {}) {
  const f = normaliseFilters(filters);
  return {
    name: String(name ?? '').trim(),
    filters: {
      start: f.start || null,
      end: f.end || null,
      category_id: positiveId(f.category_id),
      payment_method_id: positiveId(f.payment_method_id),
      trip_id: positiveId(f.trip_id),
      no_payment_method: f.no_payment_method,
      ids: f.ids,
      home_trip: f.home_trip,
      country: f.country || null,
    },
    search: search === null || search === undefined || search === '' ? null : String(search),
    sort: SORT_KEYS.includes(sort) ? sort : 'date',
    dir: dir === 'asc' ? 'asc' : 'desc',
    group_trips: !!groupTrips,
  };
}

/** Re-serialise a stored view (used before PUT so the whole list is canonical). */
export function toSavedViewPayload(view) {
  const v = normaliseView(view);
  return buildView(v.name, {
    filters: v.filters,
    search: v.search,
    sort: v.sort,
    dir: v.dir,
    groupTrips: v.group_trips,
  });
}

const REFERENCE_CHECKS = [
  ['category_id', 'categories', 'category'],
  ['payment_method_id', 'payment_methods', 'payment method'],
  ['trip_id', 'trips', 'trip'],
];

/**
 * Apply a view to a copy of its state. References that no longer exist in
 * `meta` are cleared and reported; every other captured field still applies.
 */
export function applyView(view, meta) {
  const v = normaliseView(view);
  const filters = normaliseFilters(v.filters);
  const skipped = [];
  for (const [key, collection, label] of REFERENCE_CHECKS) {
    const id = filters[key];
    if (!id) continue;
    const exists = (meta?.[collection] ?? []).some((row) => String(row.id) === String(id));
    if (!exists) {
      skipped.push({ key, id, label });
      filters[key] = '';
    }
  }
  return {
    filters,
    search: v.search,
    sort: v.sort,
    dir: v.dir,
    groupTrips: v.group_trips,
    skipped,
  };
}

export function formatSkipped(skipped) {
  if (!skipped?.length) return '';
  const what = skipped.map((s) => `${s.label} #${s.id}`).join(', ');
  return `Skipped ${what} because ${skipped.length === 1 ? 'it is' : 'they are'} no longer available. The rest of the view was applied.`;
}

/** Client-side name validation mirrors the server's rules for inline errors. */
export function validateViewName(name, views = [], ignoreIndex = -1) {
  const trimmed = String(name ?? '').trim();
  if (!trimmed) return 'Enter a name for this view.';
  if (trimmed.length > MAX_NAME_LENGTH) {
    return `Name must be at most ${MAX_NAME_LENGTH} characters.`;
  }
  const key = trimmed.toLowerCase();
  const duplicate = views.some(
    (view, index) => index !== ignoreIndex && String(view.name).trim().toLowerCase() === key,
  );
  if (duplicate) return `A view named “${trimmed}” already exists.`;
  return '';
}

export function viewCapError(views = []) {
  return views.length >= MAX_VIEWS ? `You can save at most ${MAX_VIEWS} views. Delete one to add another.` : '';
}

/** The live Expenses state in the shape buildView expects. */
export function captureState({ filters, search, sort, dir, groupTrips }) {
  return {
    filters: normaliseFilters(filters),
    search: search ?? '',
    sort,
    dir,
    groupTrips: !!groupTrips,
  };
}
