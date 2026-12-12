import { app } from './state.svelte.js';

const twoDp = new Intl.NumberFormat('de-CH', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const whole = new Intl.NumberFormat('de-CH', { maximumFractionDigits: 0 });

export function fmt(n, digits = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return '–';
  return digits === 0 ? whole.format(n) : twoDp.format(n);
}
/** Amount in an explicit currency. */
export function moneyIn(n, code, digits = 2) {
  return n === null || n === undefined ? '–' : `${fmt(n, digits)} ${code}`;
}
/** Amount in the display currency (the configured currency switched with the toggle). */
export function money(n, digits = 2) {
  return moneyIn(n, app.ccy, digits);
}
export function cur(n, currency) {
  return moneyIn(n, currency);
}
export function short(n) {
  if (n === null || n === undefined) return '';
  const a = Math.abs(n);
  if (a >= 10000) return (n / 1000).toFixed(0) + 'k';
  if (a >= 1000) return (n / 1000).toFixed(1) + 'k';
  return Math.round(n).toString();
}
export function pct(n, digits = 0) {
  return n === null || n === undefined ? '–' : `${n > 0 ? '+' : ''}${n.toFixed(digits)}%`;
}

const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];
export function monthLabel(m, short = false) {
  if (!m) return '';
  const [y, mo] = m.split('-').map(Number);
  const name = MONTHS[mo - 1];
  return short ? `${name.slice(0, 3)} ${String(y).slice(2)}` : `${name} ${y}`;
}
export function monthName(i) {
  return MONTHS[i].slice(0, 3);
}
export function addMonths(m, n) {
  const [y, mo] = m.split('-').map(Number);
  const i = y * 12 + (mo - 1) + n;
  return `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, '0')}`;
}
export function monthEnd(m) {
  const [y, mo] = m.split('-').map(Number);
  return `${m}-${String(new Date(y, mo, 0).getDate()).padStart(2, '0')}`;
}

// Own short names: some browsers write "Sept" in en-GB.
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const mon = (i) => MONTHS[i].slice(0, 3);
export function dayLabel(iso, today) {
  if (iso === today) return 'Today';
  const d = new Date(iso + 'T12:00:00');
  const t = new Date(today + 'T12:00:00');
  if ((t - d) / 86400000 === 1) return 'Yesterday';
  return `${WEEKDAYS[d.getDay()]} ${d.getDate()} ${mon(d.getMonth())}`;
}
export function dateLabel(iso) {
  if (!iso) return '';
  const d = new Date(iso + 'T12:00:00');
  return `${d.getDate()} ${mon(d.getMonth())} ${d.getFullYear()}`;
}
/** "17–20 Sep 2026", "28 Sep – 3 Oct 2026", "28 Dec 2025 – 3 Jan 2026". */
export function rangeLabel(from, to) {
  if (!from) return '';
  if (!to || to === from) return dateLabel(from);
  const a = new Date(from + 'T12:00:00'),
    b = new Date(to + 'T12:00:00');
  if (a.getFullYear() !== b.getFullYear()) return `${dateLabel(from)} – ${dateLabel(to)}`;
  if (a.getMonth() !== b.getMonth()) return `${a.getDate()} ${mon(a.getMonth())} – ${dateLabel(to)}`;
  return `${a.getDate()}–${dateLabel(to)}`;
}
export function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}
export function initials(name) {
  return (
    (name || '?')
      .replace(/[^\p{L}\p{N} ]/gu, '')
      .trim()
      .slice(0, 2)
      .toUpperCase() || '?'
  );
}
