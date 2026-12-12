// App-wide state: login, reference data ("meta"), layout, offline queue, toasts.
import { api, ApiError } from './api.js';

function load(key, fallback) {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : JSON.parse(v);
  } catch {
    return fallback;
  }
}
function save(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage full or blocked */
  }
}

const mq = window.matchMedia('(max-width: 820px)');

const cachedMeta = load('meta', null);
const LEGACY_ENABLED = ['CHF', 'EUR'];

const normaliseCode = (code) => String(code ?? '').trim().toUpperCase();

/** The configured currencies, or null for a pre-P6 cached meta payload. */
function configFrom(meta) {
  const c = meta?.currencies;
  const primary = normaliseCode(c?.primary);
  if (!c || !primary) return null;
  const secondary = normaliseCode(c.secondary) || null;
  const mode = c.mode === 'single' || !secondary ? 'single' : 'dual';
  const enabled = (Array.isArray(c.enabled) && c.enabled.length ? c.enabled : [primary, secondary])
    .map(normaliseCode)
    .filter(Boolean)
    .filter((code, i, all) => all.indexOf(code) === i);
  if (!enabled.includes(primary)) enabled.unshift(primary);
  return {
    primary,
    secondary: mode === 'single' ? null : secondary,
    mode,
    enabled: mode === 'single' ? [primary] : enabled,
    supported: Array.isArray(c.supported) ? c.supported : [],
  };
}

function initialCcy() {
  const saved = normaliseCode(load('ccy', ''));
  const config = configFrom(cachedMeta);
  if (!config) return saved || 'CHF';
  if (!saved || config.mode === 'single' || !config.enabled.includes(saved)) return config.primary;
  return saved;
}

export const app = $state({
  ready: false,
  loggedIn: false,
  meta: cachedMeta,
  isMobile: mq.matches,
  basis: load('basis', 'spread'), // 'spread' (cost over covered days) or 'paid' (payment date)
  ccy: initialCcy(), // currency used to show every total
  online: navigator.onLine,
  pending: load('pending', []).length,
  toast: null,
  version: 0, // bumped after every change so pages reload their data
});

// Remember the reconciled value even when storage held a now-disabled currency.
save('ccy', app.ccy);

mq.addEventListener('change', (e) => (app.isMobile = e.matches));
window.addEventListener('online', () => {
  app.online = true;
  flushQueue();
});
window.addEventListener('offline', () => (app.online = false));

export function setBasis(b) {
  app.basis = b;
  save('basis', b);
}

/** Configured currency metadata (null until a P6 meta payload is available). */
export function currencyConfig() {
  return configFrom(app.meta);
}

export function isSingle() {
  return currencyConfig()?.mode === 'single';
}

/** Enabled currency codes, in configured primary/secondary order. */
export function enabledCurrencies() {
  return currencyConfig()?.enabled ?? [...LEGACY_ENABLED];
}

export function primaryCurrency() {
  return currencyConfig()?.primary ?? app.ccy ?? LEGACY_ENABLED[0];
}

export function supportedCurrencies() {
  return currencyConfig()?.supported ?? [];
}

/** Set the display currency. Disabled currencies (and secondary in single mode) are ignored. */
export function setCcy(c) {
  const code = normaliseCode(c);
  if (!code || !enabledCurrencies().includes(code)) return false;
  app.ccy = code;
  save('ccy', code);
  return true;
}

export function toggleCcy() {
  const config = currencyConfig();
  if (config?.mode === 'single') return;
  if (config?.secondary) {
    setCcy(app.ccy === config.primary ? config.secondary : config.primary);
    return;
  }
  // Legacy cached meta without currency configuration.
  const enabled = enabledCurrencies();
  if (enabled.length > 1) setCcy(app.ccy === enabled[0] ? enabled[1] : enabled[0]);
}

const hasOwn = (row, key) => Object.prototype.hasOwnProperty.call(row ?? {}, key);

/** The converted field that matches the active display currency. */
export function inCcyField(_row) {
  const config = currencyConfig();
  const showingSecondary = config?.mode === 'dual' && app.ccy === config?.secondary;
  return showingSecondary ? 'amount_alt' : 'amount_display';
}

/** Amount of an expense/income row in the display currency.
 *
 * A field that is present but null is an explicit "rate unavailable" state:
 * never replace it with the other canonical amount.  Only old payloads that
 * predate display fields fall back to the legacy CHF/EUR pair.
 */
export function inCcy(row) {
  if (!row) return row;
  const field = inCcyField(row);
  if (hasOwn(row, field)) return row[field];
  // Older API payloads only carried the canonical CHF/EUR pair.
  return app.ccy === 'EUR' ? row.amount_eur : row.amount_chf;
}

/** True when the active display-currency value of a row is unavailable.
 *
 * Display-aware payloads mark the selected field directly.  Legacy payloads
 * only have the canonical CHF/EUR pair, so a present-but-null canonical value
 * is the unavailable signal there too.
 */
export function inCcyUnavailable(row) {
  if (!row) return false;
  const field = inCcyField(row);
  if (hasOwn(row, field)) {
    return row[`${field}_unavailable`] === true || row[field] === null || row[field] === undefined;
  }
  const legacy = app.ccy === 'EUR' ? 'amount_eur' : 'amount_chf';
  return hasOwn(row, legacy) && (row[legacy] === null || row[legacy] === undefined);
}

/** The configured secondary currency, or null in single-currency mode. */
export const otherCcy = () => {
  const config = currencyConfig();
  return config?.mode === 'dual' ? config.secondary : null;
};

/** Keep app.ccy valid after a meta refresh (or a currency settings save). */
function reconcileCcy() {
  const config = currencyConfig();
  if (!config) return;
  const next =
    config.mode === 'single' || !config.enabled.includes(app.ccy) ? config.primary : app.ccy;
  if (next !== app.ccy) {
    app.ccy = next;
    save('ccy', next);
  }
}

export function changed() {
  app.version++;
}

let toastTimer;
export function toast(msg, kind = 'ok', action = null) {
  app.toast = { msg, kind, action };
  clearTimeout(toastTimer);
  const ms = action?.timeout ?? (kind === 'err' ? 4500 : kind === 'warn' ? 5000 : 2600);
  toastTimer = setTimeout(() => (app.toast = null), ms);
}

export function dismissToast() {
  clearTimeout(toastTimer);
  app.toast = null;
}

/** Run the toast's button (e.g. Undo) and surface any failure in a new toast. */
export async function runToastAction() {
  const action = app.toast?.action;
  dismissToast();
  if (!action?.run) return;
  try {
    await action.run();
  } catch (e) {
    toast(e?.message || 'The action failed', 'err');
  }
}

/**
 * Confirm a soft delete and offer a short-lived Undo action.  `ids` are the
 * rows that really moved, as returned by the bulk-delete endpoint.
 */
export function notifyDeleted(message, ids) {
  const deleted = [...new Set(ids)];
  changed();
  loadMeta().catch(() => {});
  if (!deleted.length) return toast(message);
  toast(message, 'ok', {
    label: 'Undo',
    timeout: 8000,
    run: async () => {
      if (deleted.length === 1) {
        await api(`/expenses/${deleted[0]}/restore`, { method: 'POST' });
      } else {
        await api('/expenses/bulk-restore', { method: 'POST', body: { ids: deleted } });
      }
      changed();
      await loadMeta().catch(() => {});
      toast(deleted.length === 1 ? 'Expense restored' : `${deleted.length} expenses restored`);
    },
  });
}

export async function loadMeta() {
  const m = await api('/meta');
  app.meta = m;
  save('meta', m);
  reconcileCcy();
  return m;
}

// Lookup helpers
export const cat = (id) => app.meta?.categories.find((c) => c.id === id);
export const pm = (id) => app.meta?.payment_methods.find((p) => p.id === id);
export const trip = (id) => app.meta?.trips.find((t) => t.id === id);

// ---------------------------------------------------------------- offline queue
function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

/** Create an expense; if the server can't be reached, keep it and send it later. */
export async function createExpense(payload) {
  const body = { ...payload, client_id: payload.client_id || uuid() };
  try {
    const saved = await api('/expenses', { method: 'POST', body });
    changed();
    return { saved, queued: false };
  } catch (e) {
    if (e instanceof ApiError && e.offline) {
      const q = load('pending', []);
      q.push(body);
      save('pending', q);
      app.pending = q.length;
      return { saved: null, queued: true };
    }
    throw e;
  }
}

let flushing = false;

/** True when a queued entry's currency was switched off after it was saved offline. */
function currencyDisabled(code) {
  if (!app.meta?.currencies) return false; // no config yet: let the server validate
  const wanted = normaliseCode(code);
  return !!wanted && !enabledCurrencies().includes(wanted);
}

export async function flushQueue() {
  if (flushing) return;
  flushing = true;
  try {
    let q = load('pending', []);
    let sent = 0;
    let failed = 0;
    let fxPending = 0;
    while (q.length) {
      const entry = q[0];
      if (currencyDisabled(entry.currency)) {
        // Never silently convert or drop an offline entry: keep it for review.
        failed++;
        const message = `Currency ${normaliseCode(entry.currency)} is no longer enabled. This offline entry was kept here unchanged; re-enable that currency or discard it.`;
        save('failed', [...load('failed', []), { ...entry, error: message }]);
        toast(`Could not sync "${entry.name}": ${message}`, 'err');
        q = q.slice(1);
        save('pending', q);
        app.pending = q.length;
        continue;
      }
      try {
        const saved = await api('/expenses', { method: 'POST', body: entry });
        // A row saved with a pending conversion is a success, not a retry-loop
        // failure: the original amount is stored and can be repaired later.
        if (saved?.fx_unavailable) fxPending++;
        sent++;
      } catch (e) {
        if (e instanceof ApiError && (e.offline || e.status === 401)) break; // try again later
        // Rejected by the server: keep it aside (Settings > Data) instead of losing it.
        failed++;
        save('failed', [...load('failed', []), { ...entry, error: e.message }]);
        toast(`Could not sync "${entry.name}": ${e.message}`, 'err');
      }
      q = q.slice(1);
      save('pending', q);
      app.pending = q.length;
    }
    if (sent) {
      if (fxPending) {
        toast(
          `${fxPending} offline expense${fxPending > 1 ? 's were' : ' was'} saved; exchange rate unavailable, conversion pending`,
          'warn',
        );
      } else if (!failed) {
        toast(`Synced ${sent} offline expense${sent > 1 ? 's' : ''}`);
      }
      changed();
    }
  } finally {
    flushing = false;
  }
}

export function pendingItems() {
  return load('pending', []);
}
