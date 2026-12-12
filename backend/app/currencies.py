"""Static currency catalog and per-install currency configuration.

The catalog mirrors the currencies supplied by the Frankfurter/ECB provider.
It is deliberately static: validating a currency must never need network
access.  The selected primary/secondary currencies live in the existing
``settings`` table so enabling the feature needs no config schema change.
"""
from __future__ import annotations

from typing import Iterable

# code -> English name.  Order is the order shown by the API.
CURRENCY_NAMES: dict[str, str] = {
    "AUD": "Australian dollar",
    "BRL": "Brazilian real",
    "CAD": "Canadian dollar",
    "CHF": "Swiss franc",
    "CNY": "Chinese yuan",
    "CZK": "Czech koruna",
    "DKK": "Danish krone",
    "EUR": "Euro",
    "GBP": "British pound",
    "HKD": "Hong Kong dollar",
    "HUF": "Hungarian forint",
    "IDR": "Indonesian rupiah",
    "ILS": "Israeli new shekel",
    "INR": "Indian rupee",
    "ISK": "Icelandic króna",
    "JPY": "Japanese yen",
    "KRW": "South Korean won",
    "MXN": "Mexican peso",
    "MYR": "Malaysian ringgit",
    "NOK": "Norwegian krone",
    "NZD": "New Zealand dollar",
    "PHP": "Philippine peso",
    "PLN": "Polish złoty",
    "RON": "Romanian leu",
    "SEK": "Swedish krona",
    "SGD": "Singapore dollar",
    "THB": "Thai baht",
    "TRY": "Turkish lira",
    "USD": "United States dollar",
    "ZAR": "South African rand",
}

SUPPORTED_CURRENCIES: tuple[str, ...] = tuple(CURRENCY_NAMES)
CURRENCY_CODES = frozenset(CURRENCY_NAMES)

PRIMARY_KEY = "currency_primary"
SECONDARY_KEY = "currency_secondary"
DEFAULT_PRIMARY = "CHF"
DEFAULT_SECONDARY = "EUR"


class CurrencyConfigError(ValueError):
    """A requested currency or configuration is not acceptable."""


def normalise(code: object) -> str:
    """Uppercase/strip a currency code (``None`` becomes ``""``)."""
    return str(code or "").strip().upper()


def is_supported(code: object) -> bool:
    return normalise(code) in CURRENCY_CODES


def validate_config(primary: object, secondary: object = None) -> dict:
    """Validate a full configuration before anything is written.

    ``primary`` is required and supported; ``secondary`` may be NULL/empty
    (single-currency mode) or a different supported code.  Returns the
    normalised pair.  Raises :class:`CurrencyConfigError` otherwise.
    """
    code = normalise(primary)
    if not code:
        raise CurrencyConfigError("A primary currency is required")
    if not is_supported(code):
        raise CurrencyConfigError(f"Unsupported primary currency '{primary}'")
    other = normalise(secondary) if secondary not in (None, "") else None
    if other is not None:
        if not is_supported(other):
            raise CurrencyConfigError(f"Unsupported secondary currency '{secondary}'")
        if other == code:
            raise CurrencyConfigError("The secondary currency must differ from the primary")
    return {"primary": code, "secondary": other}


def currency_name(code: object) -> str | None:
    """English name for a supported code, else ``None``."""
    return CURRENCY_NAMES.get(normalise(code))


def default_config() -> dict:
    """The historical CHF + EUR configuration used when no keys exist."""
    return {"primary": DEFAULT_PRIMARY, "secondary": DEFAULT_SECONDARY}


def catalog() -> list[dict]:
    """The supported currencies as ``[{"code", "name"}, ...]``."""
    return [{"code": code, "name": name} for code, name in CURRENCY_NAMES.items()]


def enabled_codes(primary: str, secondary: str | None) -> list[str]:
    return [primary] if not secondary or secondary == primary else [primary, secondary]


def mode_for(primary: str, secondary: str | None) -> str:
    return "single" if not secondary or secondary == primary else "dual"


def _setting_map(conn, keys: Iterable[str]) -> dict[str, object]:
    keys = list(keys)
    if not keys:
        return {}
    marks = ",".join("?" * len(keys))
    return {
        row[0]: row[1]
        for row in conn.execute(
            f"SELECT key, value FROM settings WHERE key IN ({marks})", keys
        )
    }


def get_config(conn) -> dict:
    """Read the configured currencies, defaulting to CHF/EUR.

    Missing keys preserve the behaviour of existing installs.  A NULL/empty
    secondary means single-currency mode.  Invalid stored values fall back to
    the safe defaults rather than breaking every request.
    """
    stored = _setting_map(conn, (PRIMARY_KEY, SECONDARY_KEY))
    primary = normalise(stored.get(PRIMARY_KEY)) or DEFAULT_PRIMARY
    if not is_supported(primary):
        primary = DEFAULT_PRIMARY
    if SECONDARY_KEY in stored:
        raw = stored[SECONDARY_KEY]
        secondary = normalise(raw) if raw is not None else ""
        secondary = secondary or None
        if secondary is not None and not is_supported(secondary):
            secondary = None
    else:
        secondary = DEFAULT_SECONDARY
    if secondary == primary:
        secondary = None
    return {
        "primary": primary,
        "secondary": secondary,
        "mode": mode_for(primary, secondary),
        "enabled": enabled_codes(primary, secondary),
        "supported": catalog(),
    }


def is_enabled(conn, code: object) -> bool:
    return normalise(code) in get_config(conn)["enabled"]


def require_enabled(conn, code: object) -> str:
    """Return the normalised code, or raise if unsupported/currently disabled.

    New rows must use an enabled currency.  Existing rows are allowed to keep
    their recorded currency when it has since been disabled (callers compare
    with the old row before validating).
    """
    normalised = normalise(code)
    if not normalised:
        raise CurrencyConfigError("A currency is required")
    if not is_supported(normalised):
        raise CurrencyConfigError(f"Unsupported currency '{code}'")
    if not is_enabled(conn, normalised):
        raise CurrencyConfigError(
            f"Currency {normalised} is not enabled; enabled: "
            + ", ".join(get_config(conn)["enabled"])
        )
    return normalised


def store_config(conn, primary: str, secondary: str | None) -> dict:
    """Validate and persist a configuration, returning its API shape.

    Validation happens before the first write so a rejected request leaves the
    stored settings untouched.
    """
    config = validate_config(primary, secondary)
    primary, secondary = config["primary"], config["secondary"]
    sql = conn.dialect.upsert(
        "settings", ["key", "value"], ["key"], update_columns=["value"]
    )
    conn.execute(sql, (PRIMARY_KEY, primary))
    conn.execute(sql, (SECONDARY_KEY, secondary))
    return {
        "primary": primary,
        "secondary": secondary,
        "mode": mode_for(primary, secondary),
        "enabled": enabled_codes(primary, secondary),
        "supported": catalog(),
    }