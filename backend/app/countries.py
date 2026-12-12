"""Country catalog: validation, standard names, aliases and settings storage.

The backend owns the only country alias/name table. The frontend receives the
catalog plus these maps from ``/api/meta`` and keeps no country table of its own.

The ``country_catalog`` setting is an ordered list of ``{code, name, quick}``.
``quick`` entries are the buttons in the expense form; the other entries live
behind the always-present "Other" button. The legacy ``known_countries``
setting is migrated on read (same order, all quick, standard names).
"""
from __future__ import annotations

import json
import re

CATALOG_KEY = "country_catalog"
KNOWN_KEY = "known_countries"

DEFAULT_COUNTRIES = ["CH", "FR", "IT"]

# Standard English names for codes we know. Custom catalog entries carry their
# own name; unknown historical codes fall back to the code itself.
STANDARD_NAMES = {
    "CH": "Switzerland",
    "FR": "France",
    "IT": "Italy",
    "DE": "Germany",
    "ES": "Spain",
    "GR": "Greece",
    "DK": "Denmark",
    "GB": "United Kingdom",
    "MX": "Mexico",
    "NO": "Norway",
    "AT": "Austria",
    "PT": "Portugal",
    "NL": "Netherlands",
    "BE": "Belgium",
    "LU": "Luxembourg",
    "IE": "Ireland",
    "SE": "Sweden",
    "FI": "Finland",
    "PL": "Poland",
    "CZ": "Czechia",
    "HU": "Hungary",
    "HR": "Croatia",
    "SI": "Slovenia",
    "TR": "Türkiye",
    "US": "United States",
    "CA": "Canada",
    "JP": "Japan",
    "CN": "China",
    "TH": "Thailand",
}

# Lower-case aliases (names in several languages, common abbreviations) -> code.
COUNTRY_NAMES = {
    "italy": "IT", "italia": "IT", "italie": "IT",
    "france": "FR", "francia": "FR", "frankreich": "FR",
    "switzerland": "CH", "svizzera": "CH", "suisse": "CH", "schweiz": "CH",
    "germany": "DE", "germania": "DE", "deutschland": "DE",
    "spain": "ES", "spagna": "ES", "espana": "ES", "españa": "ES",
    "greece": "GR", "grecia": "GR",
    "denmark": "DK", "danimarca": "DK",
    "united kingdom": "GB", "uk": "GB", "great britain": "GB", "england": "GB",
    "inghilterra": "GB",
    "mexico": "MX", "messico": "MX",
    "norway": "NO", "norvegia": "NO",
    "austria": "AT", "österreich": "AT", "osterreich": "AT",
    "portugal": "PT", "portogallo": "PT",
    "netherlands": "NL", "nederland": "NL", "pays-bas": "NL",
    "belgium": "BE", "belgique": "BE",
    "luxembourg": "LU",
    "ireland": "IE",
    "sweden": "SE",
    "finland": "FI",
    "poland": "PL",
    "czechia": "CZ",
    "hungary": "HU",
    "croatia": "HR",
    "slovenia": "SI",
    "turkey": "TR",
    "united states": "US", "usa": "US",
    "canada": "CA",
    "japan": "JP",
    "china": "CN",
    "thailand": "TH",
}

# The backend's historical name for the alias -> code table.
COUNTRY_ALIASES = COUNTRY_NAMES

CODE_RE = re.compile(r"^[A-Z0-9 .'_-]{2,12}$")
MAX_NAME_LENGTH = 60


def normalise_code(value) -> str:
    """Trim and upper-case a country code (validation is separate)."""
    return str(value or "").strip().upper()


def valid_code(code: str) -> bool:
    return bool(CODE_RE.fullmatch(code))


def standard_name(code: str) -> str:
    return STANDARD_NAMES.get(code, code)


def country_code(text: str | None, names: dict[str, str] | None = None) -> str | None:
    """'Italy' / 'italia' / 'it' -> 'IT'; unknown names are kept as typed.

    ``names`` may include the catalog's custom code -> name mapping, so a
    custom name typed in a trip also resolves to its code.
    """
    s = (text or "").strip()
    if not s:
        return None
    key = s.lower()
    if key in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[key]
    if names:
        for code, name in names.items():
            if str(name).strip().lower() == key:
                return code
    return s.upper() if len(s) <= 3 else s


def default_catalog() -> list[dict]:
    return [{"code": code, "name": standard_name(code), "quick": True} for code in DEFAULT_COUNTRIES]


def _json_list(raw):
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, list) else None


def _setting(conn, key: str):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _entry(value, *, strict: bool = False) -> dict | None:
    if not isinstance(value, dict):
        return None
    code = normalise_code(value.get("code"))
    if not code:
        return None
    if strict and not valid_code(code):
        return None
    name = str(value.get("name") or "").strip() or standard_name(code)
    if len(name) > MAX_NAME_LENGTH:
        if strict:
            return None
        name = name[:MAX_NAME_LENGTH]
    return {"code": code, "name": name, "quick": bool(value.get("quick", True))}


def load_catalog(conn) -> list[dict]:
    """Read the ordered catalog, migrating the legacy quick-code list on read."""
    stored = _json_list(_setting(conn, CATALOG_KEY))
    if stored is not None:
        out: list[dict] = []
        seen: set[str] = set()
        for item in stored:
            entry = _entry(item)
            if entry is None or entry["code"] in seen:
                continue
            seen.add(entry["code"])
            out.append(entry)
        if out:
            if not any(e["quick"] for e in out):
                out[0]["quick"] = True
            return out

    known = _json_list(_setting(conn, KNOWN_KEY))
    if known is not None:
        out = []
        seen = set()
        for value in known:
            if not isinstance(value, str):
                continue
            code = normalise_code(value)
            if not code or code in seen:
                continue
            seen.add(code)
            out.append({"code": code, "name": standard_name(code), "quick": True})
        if out:
            return out
    return default_catalog()


def quick_codes(catalog: list[dict]) -> list[str]:
    return [entry["code"] for entry in catalog if entry["quick"]]


def catalog_names(catalog: list[dict]) -> dict[str, str]:
    """Standard names plus the catalog's custom names (catalog wins)."""
    names = dict(STANDARD_NAMES)
    for entry in catalog:
        names[entry["code"]] = entry["name"]
    return names


def store_catalog(conn, catalog: list[dict]) -> None:
    """Persist the full catalog and mirror its quick codes for old clients."""
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (CATALOG_KEY, json.dumps(catalog, ensure_ascii=False)),
    )
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (KNOWN_KEY, json.dumps(quick_codes(catalog))),
    )