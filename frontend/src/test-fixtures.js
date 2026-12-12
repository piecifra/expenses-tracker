// Deterministic /api/meta payload shared by the component tests.
// A factory so tests can mutate their copy without leaking state.
export const currencyCatalog = [
  ['AUD', 'Australian dollar'],
  ['BRL', 'Brazilian real'],
  ['CAD', 'Canadian dollar'],
  ['CHF', 'Swiss franc'],
  ['CNY', 'Chinese yuan'],
  ['CZK', 'Czech koruna'],
  ['DKK', 'Danish krone'],
  ['EUR', 'Euro'],
  ['GBP', 'British pound'],
  ['HKD', 'Hong Kong dollar'],
  ['HUF', 'Hungarian forint'],
  ['IDR', 'Indonesian rupiah'],
  ['ILS', 'Israeli new shekel'],
  ['INR', 'Indian rupee'],
  ['ISK', 'Icelandic króna'],
  ['JPY', 'Japanese yen'],
  ['KRW', 'South Korean won'],
  ['MXN', 'Mexican peso'],
  ['MYR', 'Malaysian ringgit'],
  ['NOK', 'Norwegian krone'],
  ['NZD', 'New Zealand dollar'],
  ['PHP', 'Philippine peso'],
  ['PLN', 'Polish złoty'],
  ['RON', 'Romanian leu'],
  ['SEK', 'Swedish krona'],
  ['SGD', 'Singapore dollar'],
  ['THB', 'Thai baht'],
  ['TRY', 'Turkish lira'],
  ['USD', 'United States dollar'],
  ['ZAR', 'South African rand'],
].map(([code, name]) => ({ code, name }));

export function makeMeta() {
  const country_catalog = [
    { code: 'CH', name: 'Switzerland', quick: true },
    { code: 'FR', name: 'France', quick: true },
    { code: 'IT', name: 'Italy', quick: true },
  ];
  return {
    today: '2026-09-30',
    categories: [
      {
        id: 1,
        name: 'Groceries',
        color: '#00b894',
        essential: 1,
        is_travel: 0,
        is_rent: 0,
        sort: 0,
        archived: 0,
        count: 0,
      },
      { id: 2, name: 'Food', color: '#e17055', essential: 0, is_travel: 0, is_rent: 0, sort: 1, archived: 0, count: 0 },
    ],
    payment_methods: [
      {
        id: 1,
        name: 'Cash',
        is_card: 0,
        currency: 'CHF',
        cycle_day: 1,
        cashback_pct: null,
        sort: 0,
        archived: 0,
        reviewed: 1,
        count: 0,
      },
      {
        id: 2,
        name: 'Card A',
        is_card: 1,
        currency: 'CHF',
        cycle_day: 20,
        cashback_pct: null,
        sort: 1,
        archived: 0,
        reviewed: 1,
        count: 0,
      },
    ],
    trips: [],
    names: ['Alpine Market'],
    defaults: { payment_method_id: 1, payment_method_is_explicit: true, currency: 'CHF' },
    currencies: {
      primary: 'CHF',
      secondary: 'EUR',
      mode: 'dual',
      enabled: ['CHF', 'EUR'],
      supported: currencyCatalog.map((c) => ({ ...c })),
    },
    count: 0,
    first_date: null,
    countries: [],
    known_countries: country_catalog.filter((c) => c.quick).map((c) => c.code),
    country_catalog,
    country_names: Object.fromEntries(country_catalog.map((c) => [c.code, c.name])),
    country_aliases: Object.fromEntries(country_catalog.map((c) => [c.name.toLowerCase(), c.code])),
  };
}

export function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}
