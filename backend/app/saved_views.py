"""Named saved expense views (Q1): validation and settings storage.

Views live in the main ``settings`` table under ``saved_expense_views`` as a
JSON list, so they need no schema change.  A view captures the Expenses filter
state (concrete dates, category/payment-method/trip ids, no-payment-method,
ids, home-trip and country), the search text, sort column/direction and the
trip-grouping choice.  References are intentionally *not* checked against the
categories/payment_methods/trips tables: a view may outlive a referenced row,
and the client skips stale filters when applying it.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)

SETTINGS_KEY = "saved_expense_views"
MAX_VIEWS = 20
MAX_NAME_LENGTH = 40
MAX_SEARCH_LENGTH = 200
MAX_COUNTRY_LENGTH = 40
MAX_IDS = 5000
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

#: Must stay in sync with ``routes_data.SORTS`` (the expense list's sort keys).
SORT_KEYS = ("date", "name", "amount", "category", "payment_method", "trip", "created")
SortKey = Literal["date", "name", "amount", "category", "payment_method", "trip", "created"]


class SavedViewFilters(BaseModel):
    """The Expenses query state captured by a saved view.

    ``start``/``end`` are concrete ISO dates (never relative presets).  Ids are
    positive integers; their existence is deliberately not required.  ``ids``
    accepts the comma-separated form used by the Expenses URL as a convenience
    and is stored as a list.  Unknown keys are rejected.
    """

    model_config = ConfigDict(extra="forbid")

    start: str | None = Field(None, max_length=10)
    end: str | None = Field(None, max_length=10)
    category_id: int | None = Field(None, ge=1)
    payment_method_id: int | None = Field(None, ge=1)
    trip_id: int | None = Field(None, ge=1)
    no_payment_method: bool = False
    ids: list[Annotated[int, Field(ge=1)]] = Field(default_factory=list, max_length=MAX_IDS)
    home_trip: bool = False
    country: str | None = Field(None, max_length=MAX_COUNTRY_LENGTH)
    # Search text may travel with the filter state; it is not a filter itself.
    search: str | None = Field(None, max_length=MAX_SEARCH_LENGTH)
    q: str | None = Field(None, max_length=MAX_SEARCH_LENGTH)

    @field_validator("start", "end", mode="before")
    @classmethod
    def empty_date_is_none(cls, value):
        return None if value == "" else value

    @field_validator("start", "end")
    @classmethod
    def concrete_date(cls, value):
        if value is None:
            return None
        if not isinstance(value, str) or not DATE_RE.fullmatch(value):
            raise ValueError("must be a concrete date in YYYY-MM-DD format")
        try:
            dt.date.fromisoformat(value)
        except ValueError:
            raise ValueError("must be a concrete date in YYYY-MM-DD format") from None
        return value

    @field_validator("category_id", "payment_method_id", "trip_id", mode="before")
    @classmethod
    def empty_id_is_none(cls, value):
        return None if value == "" else value

    @field_validator("no_payment_method", "home_trip", mode="before")
    @classmethod
    def empty_bool_is_false(cls, value):
        return False if value == "" else value

    @field_validator("ids", mode="before")
    @classmethod
    def parse_ids(cls, value):
        if value is None or value == "":
            return []
        if isinstance(value, str):
            parts = [part.strip() for part in value.split(",") if part.strip()]
            if len(parts) > MAX_IDS:
                raise ValueError(f"At most {MAX_IDS} ids are allowed")
            try:
                return [int(part) for part in parts]
            except ValueError:
                raise ValueError("ids must be a comma-separated list of integers") from None
        return value

    @field_validator("country", mode="before")
    @classmethod
    def empty_country_is_none(cls, value):
        return None if value == "" else value

    @field_validator("search", "q", mode="before")
    @classmethod
    def empty_search_is_none(cls, value):
        return None if value == "" else value


class SavedView(SavedViewFilters):
    """One named Expenses view: filters/search plus list presentation.

    The filter keys may be sent either inside a ``filters`` object (the
    canonical form) or, for clients that mirror the Expenses query string,
    as top-level fields; the two forms cannot be mixed.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    filters: SavedViewFilters | None = None
    search: str | None = Field(None, max_length=MAX_SEARCH_LENGTH)
    q: str | None = Field(None, max_length=MAX_SEARCH_LENGTH)
    sort: SortKey = "date"
    dir: Literal["asc", "desc"] = "desc"
    group_trips: StrictBool = False

    @model_validator(mode="after")
    def one_filter_shape(self):
        flat = any(key in self.model_fields_set for key in FILTER_KEYS)
        if self.filters is not None and flat:
            raise ValueError(
                "Provide filter keys either inside 'filters' or at the top level, not both"
            )
        return self

    @field_validator("name", mode="before")
    @classmethod
    def clean_name(cls, value):
        if not isinstance(value, str):
            return value  # let Pydantic report the type error
        name = value.strip()
        if not 1 <= len(name) <= MAX_NAME_LENGTH:
            raise ValueError(
                f"Saved view name must be 1–{MAX_NAME_LENGTH} characters after trimming"
            )
        return name

    @field_validator("search", "q", mode="before")
    @classmethod
    def empty_search_is_none(cls, value):
        return None if value == "" else value


#: Filter keys accepted either inside ``filters`` or at the top level.
FILTER_KEYS = (
    "start",
    "end",
    "category_id",
    "payment_method_id",
    "trip_id",
    "no_payment_method",
    "ids",
    "home_trip",
    "country",
)


class SavedViewsIn(BaseModel):
    """PUT body: the complete list, replaced atomically."""

    model_config = ConfigDict(extra="forbid")

    views: list[SavedView] = Field(max_length=MAX_VIEWS)

    @field_validator("views")
    @classmethod
    def unique_names(cls, views):
        seen: set[str] = set()
        for view in views:
            key = view.name.casefold()
            if key in seen:
                raise ValueError(f"Duplicate saved view name: {view.name!r}")
            seen.add(key)
        return views


def _setting(conn, key: str):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def load_saved_views(conn) -> list[dict]:
    """Read the stored list, ignoring malformed entries/legacy values."""
    raw = _setting(conn, SETTINGS_KEY)
    if not raw:
        return []
    try:
        stored = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(stored, list):
        return []
    out = []
    for item in stored:
        try:
            SavedView.model_validate(item)
        except ValidationError:
            continue
        out.append(item)
    return out


def store_saved_views(conn, views: list[dict]) -> None:
    """Replace the whole list in one settings row (caller commits)."""
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, json.dumps(views, ensure_ascii=False)),
    )