// Country helpers. The backend owns the alias/name table: this module only
// reads the catalog and maps exposed by /api/meta. No country map lives here.

// Sentinel for the always-available "Other" choice. A non-printable value so
// it can never collide with a real country code.
export const OTHER = '\u0000other';

/** Ordered catalog from meta, with a fallback for meta cached by an older backend. */
export function countryCatalog(meta) {
  const stored = Array.isArray(meta?.country_catalog) ? meta.country_catalog : null;
  if (stored?.length) {
    return stored.map((c) => ({ code: c.code, name: c.name ?? c.code, quick: !!c.quick }));
  }
  const quick = meta?.known_countries?.length ? meta.known_countries : ['CH', 'FR', 'IT'];
  return quick.map((code) => ({ code, name: meta?.country_names?.[code] ?? code, quick: true }));
}

export const quickCountries = (meta) => countryCatalog(meta).filter((c) => c.quick);
export const otherCountries = (meta) => countryCatalog(meta).filter((c) => !c.quick);

export function countryName(meta, code) {
  if (!code) return '';
  return meta?.country_names?.[code] ?? code;
}

/** Resolve an alias/name to a code using only the backend-provided maps. */
export function countryCode(meta, text) {
  const s = String(text ?? '').trim();
  if (!s) return null;
  const key = s.toLowerCase();
  const aliases = meta?.country_aliases ?? {};
  if (aliases[key]) return aliases[key];
  const names = meta?.country_names ?? {};
  for (const [code, name] of Object.entries(names)) {
    if (String(name).trim().toLowerCase() === key) return code;
  }
  return s.length <= 3 ? s.toUpperCase() : s;
}
