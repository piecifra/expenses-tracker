"""Request bodies (validated by Pydantic)."""
from __future__ import annotations

import datetime as dt
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, field_validator

from .countries import MAX_NAME_LENGTH, normalise_code, valid_code
from .currencies import is_supported, normalise


def _supported_currency(value: str) -> str:
    code = normalise(value)
    if not is_supported(code):
        raise ValueError(f"Unsupported currency '{value}'")
    return code


# A validated currency code from the static catalog (offline validation).
SupportedCurrency = Annotated[str, AfterValidator(_supported_currency)]


class Login(BaseModel):
    password: str = Field(min_length=1, max_length=500)


class CurrencyConfigIn(BaseModel):
    """The configured primary/secondary currencies (secondary None = single)."""

    primary: SupportedCurrency
    # Required key: null/"" explicitly selects single-currency mode.
    secondary: SupportedCurrency | None

    @field_validator("secondary", mode="before")
    @classmethod
    def empty_secondary(cls, v):
        if isinstance(v, str) and not v.strip():
            return None
        return v


class ExpenseIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    amount: float = Field(ge=-1_000_000, le=1_000_000)
    currency: SupportedCurrency = "CHF"
    date: dt.date
    category_id: int
    notes: str | None = Field(None, max_length=2000)
    days: int | None = Field(None, ge=1, le=3660)
    covers_from: dt.date | None = None
    trip_id: int | None = None
    new_trip: str | None = Field(None, max_length=120)  # create a trip on the fly
    payment_method_id: int | None = None
    home_trip: bool = False  # spent during a hometown trip (family, teleworking from home…)
    country: str | None = Field(None, max_length=40)  # CH, FR, IT…
    fx_chf_eur: float | None = Field(None, gt=0, lt=10)  # manual override of the exchange rate
    client_id: str | None = Field(None, max_length=64)

    @field_validator("name", "notes", "new_trip")
    @classmethod
    def strip(cls, v):
        if v is None:
            return v
        v = v.strip()
        return v or None


class BulkUpdate(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    category_id: int | None = None
    payment_method_id: int | None = None
    trip_id: int | None = None
    home_trip: bool | None = None
    country: str | None = Field(None, max_length=40)
    clear_payment_method: bool = False
    clear_trip: bool = False
    clear_country: bool = False  # takes precedence over country


class IdList(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)


class DefaultPaymentMethodIn(BaseModel):
    """The payment method pre-selected in the expense form. null = use last used."""
    payment_method_id: int | None = None


class CountryEntry(BaseModel):
    """One entry of the ordered country catalog."""
    code: str
    name: str
    quick: bool = True

    @field_validator("code")
    @classmethod
    def clean_code(cls, v):
        code = normalise_code(v)
        if not valid_code(code):
            raise ValueError(
                "Country code must be 2–12 characters: A-Z, 0-9, space, dot, apostrophe, underscore or hyphen"
            )
        return code

    @field_validator("name")
    @classmethod
    def clean_name(cls, v):
        name = (v or "").strip()
        if not 1 <= len(name) <= MAX_NAME_LENGTH:
            raise ValueError(f"Country name must be 1–{MAX_NAME_LENGTH} characters")
        return name


class CountryCatalogIn(BaseModel):
    """The full ordered catalog; the quick entries are the expense-form buttons."""
    countries: list[CountryEntry] = Field(min_length=1, max_length=200)

    @field_validator("countries")
    @classmethod
    def clean(cls, v):
        out = []
        seen = set()
        for entry in v:
            if entry.code in seen:
                continue
            seen.add(entry.code)
            out.append(entry)
        if not any(entry.quick for entry in out):
            raise ValueError("At least one quick country is required")
        return out


class KnownCountriesIn(BaseModel):
    """Compatibility view: the quick country codes offered in the expense form."""
    countries: list[str] = Field(min_length=1, max_length=20)

    @field_validator("countries")
    @classmethod
    def clean(cls, v):
        out = []
        for value in v:
            code = normalise_code(value)
            if not valid_code(code):
                raise ValueError(
                    "Country code must be 2–12 characters: A-Z, 0-9, space, dot, "
                    "apostrophe, underscore or hyphen"
                )
            if code not in out:
                out.append(code)
        return out


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    color: str = Field("#8884d8", pattern=r"^#[0-9a-fA-F]{6}$")
    essential: bool = False
    is_travel: bool = False
    is_rent: bool = False
    sort: int = 0
    archived: bool = False


class PaymentMethodIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    is_card: bool = True                    # included in the statement check (card or account statements)
    currency: SupportedCurrency | None = None  # statement currency (None = configured primary)
    cycle_day: int = Field(1, ge=1, le=28)  # billing day; 1 = calendar month
    cashback_pct: float = Field(0, ge=0, le=20)  # % of each payment given back (0 = none)
    sort: int = 0
    archived: bool = False


class TripIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    country: str | None = Field(None, max_length=60)
    hometown: bool = False  # a visit back home (family): all its expenses count as hometown
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    notes: str | None = Field(None, max_length=2000)


class BudgetTotal(BaseModel):
    amount: float = Field(ge=0, le=10_000_000)
    currency: SupportedCurrency | None = None  # None = configured primary


class BudgetLine(BaseModel):
    category_id: int
    amount: float | None = Field(None, ge=0, le=10_000_000)  # None = no budget
    currency: SupportedCurrency | None = None  # None = configured primary


class BudgetsIn(BaseModel):
    total: BudgetTotal | None = None
    categories: list[BudgetLine] = []


class ShopRuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    fixed: bool | None = None  # None = back to automatic detection


class StatementIn(BaseModel):
    payment_method_id: int
    period: str = Field(pattern=r"^\d{4}-\d{2}$")
    amount: float | None = Field(None, ge=-1_000_000, le=1_000_000)  # None = remove
    notes: str | None = Field(None, max_length=500)


class IncomeIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    amount: float = Field(gt=0, le=10_000_000)
    currency: SupportedCurrency | None = None  # None = configured primary
    date: dt.date
    notes: str | None = Field(None, max_length=1000)
    fx_chf_eur: float | None = Field(None, gt=0, lt=10)


class GoalIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    target: float = Field(gt=0, le=100_000_000)
    currency: SupportedCurrency | None = None  # None = configured primary
    target_date: dt.date | None = None
    notes: str | None = Field(None, max_length=1000)
    archived: bool = False


class ContributionIn(BaseModel):
    date: dt.date
    amount: float = Field(ge=-100_000_000, le=100_000_000)


class AlertDismiss(BaseModel):
    key: str = Field(min_length=1, max_length=200)
