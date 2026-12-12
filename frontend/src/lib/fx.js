// Shared helpers for the "exchange rate unavailable" state (P6.8).
//
// A missing rate is a first-class state, never a number: converted values are
// null and the API marks them with `<field>_unavailable`.  Original amount and
// currency always stay on the row.
import { api } from './api.js';

const hasOwn = (row, key) => Object.prototype.hasOwnProperty.call(row ?? {}, key);

/** True when a converted field is unavailable (explicit flag or present null). */
export function fieldUnavailable(row, field) {
  if (!row || !field) return false;
  if (row[`${field}_unavailable`] === true) return true;
  return hasOwn(row, field) && (row[field] === null || row[field] === undefined);
}

/** The response-level `fx_unavailable` object, also accepting it directly. */
export function fxInfo(payload) {
  if (!payload) return null;
  return payload.fx_unavailable ?? payload;
}

/** Number of affected rows in a response or `fx_unavailable` object. */
export function fxCount(payload) {
  const info = fxInfo(payload);
  const n = Number(info?.count ?? 0);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/** The contract wording used by banners and tests. */
export function fxMessage(count) {
  const n = Number(count) || 0;
  return `${n} amount${n === 1 ? '' : 's'} not converted — exchange rate unavailable`;
}

/** Rows affected by a missing rate, when the response includes them. */
export function fxRows(payload) {
  const rows = fxInfo(payload)?.rows;
  return Array.isArray(rows) ? rows : [];
}

/** Re-fetch and repair canonical conversions, then let the caller reload. */
export async function retryFx(ids) {
  return api('/fx/retry', {
    method: 'POST',
    body: Array.isArray(ids) && ids.length ? { ids } : {},
  });
}

/** Short feedback for a retry response. */
export function fxRetryFeedback(result) {
  const resolved =
    (Number(result?.expenses_resolved) || 0) +
    (Number(result?.income_resolved) || 0) +
    (Number(result?.fuel_resolved) || 0);
  const still = Array.isArray(result?.still_unavailable) ? result.still_unavailable.length : 0;
  if (still) return `${still} amount${still === 1 ? '' : 's'} still unavailable`;
  if (resolved) return `Resolved ${resolved} conversion${resolved === 1 ? '' : 's'}`;
  return 'No exchange rate available yet';
}