// Minimal hash router: #/path?key=value
export const route = $state({ path: '/', query: {} });

function parse() {
  const h = location.hash.replace(/^#/, '') || '/';
  const [p, q] = h.split('?');
  route.path = p || '/';
  route.query = Object.fromEntries(new URLSearchParams(q || ''));
}
window.addEventListener('hashchange', parse);
parse();

export function href(path, query) {
  const q = query
    ? new URLSearchParams(Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== '')).toString()
    : '';
  return '#' + path + (q ? '?' + q : '');
}

export function go(path, query, { replace = false } = {}) {
  const h = href(path, query);
  if (replace) (history.replaceState(null, '', h), parse());
  else location.hash = h.slice(1);
}

export function back(fallback = '/') {
  if (history.length > 1) history.back();
  else go(fallback);
}
