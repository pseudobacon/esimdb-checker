"""Typed data model.

The core unit of an itinerary is a *leg*: one resolved destination with a
positive integer duration (in sequential travel-day slots) and a derived data
requirement. A *Trip* is an ordered tuple of legs plus a daily data target, a
display/fees currency, and an optional total budget. Trip totals are derived
from the legs (never flattened away): total_days = sum(leg.days), required_gb =
total_days * daily_data_gb.

A *Strategy* is a complete, verifiable set of purchases that satisfies every
leg: each leg's data need is met by plan(s) that cover it, are valid for the
leg's travel days, and (for shared regional plans) draw from one shared pool.
Strategies come in three families: local-only, whole-trip (one plan covering
all legs), and hybrid (one regional plan serving a subset of whole legs plus
local plans for the rest).

Money is carried as Decimal where it enters from the API and converted to
float only at the display boundary, so totals are exact and rounding happens
once, on purpose.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from . import units


# ---------------------------------------------------------------------------
# country
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Country:
    code: str
    name: str
    slug: str
    region: str | None = None
    subregions: tuple = ()
    popularity: int = 0
    aliases: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return self.code.lower()


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------
def _gb_label(mb: int) -> str:
    """Render a raw base-1000 MB number the way the site displays it.

    "30000" -> "30 GB", "1500" -> "1.5 GB", "500" -> "500 MB". This is a pure
    rendering of the raw API number for places where no interpretation is
    available; `Plan.capacity_label` uses the resolved interpretation instead.
    The label is the provider's advertised allowance, not a byte count — the
    normalized allowance feasibility is judged on is `Plan.allowance_mb`. See
    `units.py` for the full policy.
    """
    if mb < 1000:
        return f"{mb} MB"
    g = mb / 1000
    if abs(g - round(g)) < 0.005:
        return f"{int(round(g))} GB"
    return f"{g:.2f}".rstrip("0").rstrip(".") + " GB"


@dataclass
class Plan:
    id: str
    name: str
    provider: str
    provider_slug: str | None
    prices: dict[str, float]          # currency code -> price (USD always present)
    capacity_mb: int                   # raw API value, preserved verbatim; 0 = unlimited;
                                       # per-day amount if data_cap_per == "day". The unit is
                                       # resolved in __post_init__ (units.py); see
                                       # capacity_interpretation for provenance.
    period_days: int                   # 0 = unknown validity
    data_cap_per: str | None = None # "day" (daily-refill) | None
    speed_limit: float | None = None   # kbps (None = not speed-capped)
    reduced_speed: float | None = None  # kbps
    possible_throttling: bool | None = None
    activation_type: str | None = None
    source_slug: str | None = None
    provider_popularity: int = 0
    # Extra family attributes from the folded API (retained for provenance).
    tethering: bool | None = None
    has_5g: bool = False
    is_low_latency: bool = False
    subscription: bool = False
    subscription_period: str | None = None
    networks: list = field(default_factory=list)
    has_ads: bool = False
    pay_as_you_go: bool = False
    new_user_only: bool = False
    notes: str | None = None

    def __post_init__(self) -> None:
        # Interpret the raw capacity exactly once, here: every consumer (labels,
        # both feasibility gates, JSON provenance) then reads the same result.
        self._capacity = units.interpret_capacity(
            self.capacity_mb, self.name, self.data_cap_per,
            provider_slug=self.provider_slug, period_days=self.period_days,
        )

    # ---- derived values ---------------------------------------------------
    @property
    def unlimited(self) -> bool:
        return self.capacity_mb == 0

    @property
    def capacity_interpretation(self) -> units.CapacityInterpretation:
        """The full interpretation of `capacity_mb` (provenance + confidence)."""
        return self._capacity

    @property
    def capacity_unit(self) -> str | None:
        """Resolved unit ("GB"/"MB"/"TB"/"KB"), or None when unverified/unlimited."""
        return self._capacity.unit

    @property
    def unit_basis(self) -> str:
        """Which precedence tier won: explicit (title states it), inferred
        (documented magnitude fallback), researched (provider listing states
        it for this exact plan), unverified (ambiguous, kept raw), or
        unlimited."""
        return self._capacity.basis

    @property
    def unit_confidence(self) -> str:
        return self._capacity.confidence

    @property
    def unit_note(self) -> str:
        """Provenance/assumption note: source text and cross-check outcome."""
        return self._capacity.note

    @property
    def unverified_unit(self) -> bool:
        """True when the unit could not be resolved: the raw value is retained
        and the plan is excluded from data feasibility rather than guessed."""
        return not self.unlimited and self._capacity.normalized_mb is None

    @property
    def usd_price(self) -> float | None:
        v = self.prices.get("USD")
        return float(v) if v is not None else None

    @property
    def data_gb(self) -> float:
        """The advertised amount in GB — the listing's own number (0 if unlimited).

        For interpreted plans this is the title's stated figure ("30 GB" -> 30.0,
        "1500 MB" -> 1.5), used for display and for `price_per_gb`. It is *not*
        a byte count: the allowance the provider actually delivers, under the
        provider convention (1 GB = 1024 MB), is `allowance_mb`, and that is
        what feasibility is judged on. Unverified plans fall back to the raw
        base-1000 rendering for display only.
        """
        if self.unlimited:
            return 0.0
        interp = self._capacity
        if interp.value is None or interp.unit is None:
            return float(units.advertised_gb(self.capacity_mb))
        scale = {"GB": 1, "TB": 1000, "MB": Decimal(1) / 1000,
                 "KB": Decimal(1) / 1000000}[interp.unit]
        return float(interp.value * scale)

    @property
    def allowance_mb(self) -> Decimal | None:
        """Normalized allowance in provider-convention MB (exact Decimal).

        The data the provider delivers: advertised GB rescaled at 1024
        ("30 GB" -> 30720 MB), advertised MB kept as-is ("1500 MB" -> 1500, never
        1536). 0 for unlimited — callers must check `unlimited` first and never
        treat that 0 as a finite pool. None when the unit is unverified: such
        plans are excluded from data feasibility rather than guessed at. See
        `units.py`.
        """
        if self.unlimited:
            return Decimal(0)
        return self._capacity.normalized_mb

    @property
    def daily_cap_gb(self) -> float | None:
        """Per-day cap, the advertised number in GB, for daily-refill plans only."""
        if self.is_daily_refill():
            return self.data_gb
        return None

    @property
    def daily_cap_mb(self) -> Decimal | None:
        """Per-day cap in provider-convention MB (exact), for daily-refill plans only.

        A plan advertised as 1.5 GB/day delivers 1536 MB/day; a 500 MB/day
        package delivers 500 MB/day. None when the plan is not a daily refill,
        is unlimited, or its unit is unverified.
        """
        if not self.is_daily_refill():
            return None
        if self.unlimited:
            return None
        return self._capacity.normalized_mb

    def is_daily_refill(self) -> bool:
        return self.data_cap_per == "day"

    def price_in(self, currency: str, fx: Fx | None = None) -> tuple[float | None, bool]:
        """Price in the requested currency, and whether it is price-comparable.

        Prefers a native price in the requested currency; otherwise converts the
        always-present USD price via the disclosed FX rate. Returns (None, False)
        only when conversion is impossible (target not USD, no native price, and
        FX unavailable).
        """
        currency = currency.upper()
        if currency in self.prices:
            return float(self.prices[currency]), True
        if currency == "USD":
            return self.usd_price, self.usd_price is not None
        if (self.usd_price is not None and fx is not None and fx.available
                and fx.currency == currency and fx.rate is not None):
            return self.usd_price * fx.rate, True
        return None, False

    def price_per_gb(self, currency: str, fx: Fx | None = None) -> float | None:
        """Price per *advertised* GB — the unit the provider markets the plan in."""
        price, ok = self.price_in(currency, fx)
        if not ok or price is None or self.unlimited or self.data_gb <= 0:
            return None
        return price / self.data_gb

    def capacity_label(self) -> str:
        if self.unlimited:
            return "Unlimited"
        per = "/day" if self.is_daily_refill() else ""
        interp = self._capacity
        if interp.unit is None or interp.value is None:
            return f"{self.capacity_mb} (unit unverified){per}"
        return f"{interp.value:f} {interp.unit}{per}"

    def period_label(self) -> str:
        if self.period_days == 0:
            return "—"
        return f"{self.period_days} days"

    def data_cap_label(self) -> str:
        if not self.is_daily_refill():
            return ""
        interp = self._capacity
        if interp.unit is None or interp.value is None:
            return f"up to {self.capacity_mb} (unit unverified)/day"
        return f"up to {interp.value:f} {interp.unit}/day"

    def speed_label(self) -> str:
        parts: list[str] = []
        if self.speed_limit:
            parts.append(f"{self.speed_limit / 1000:g} Mbps cap")
        if self.reduced_speed:
            parts.append(str(self.reduced_speed))
        if self.possible_throttling:
            parts.append("possible throttling")
        return " · ".join(parts) if parts else ""


# ---------------------------------------------------------------------------
# FX (disclosed conversion source)
# ---------------------------------------------------------------------------
@dataclass
class Fx:
    base: str                      # "USD"
    currency: str                  # requested/target currency
    rate: float | None          # 1 USD -> rate units of `currency`
    source: str
    date: str
    available: bool
    note: str = ""

    def convert_usd(self, usd: float | None) -> float | None:
        if usd is None or not self.available or self.rate is None:
            return None
        return usd * self.rate

    def to_dict(self) -> dict[str, Any]:
        return {
            "base": self.base,
            "currency": self.currency,
            "rate": self.rate,
            "source": self.source,
            "date": self.date,
            "available": self.available,
            "note": self.note,
        }


# ---------------------------------------------------------------------------
# itinerary: legs + trip
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Leg:
    country: Country | None   # None for a pure transfer leg (no destination)
    days: int          # charged destination days (>= 0; 0 = transfer leg)
    start_day: int     # 1-based travel-day index, inclusive (start > end for 0-day legs)
    end_day: int       # inclusive
    required_gb: float  # days * daily_rate, plus charged transfer days (see build_trip)
    transfer_days: int = 0  # uncharged transit/connectivity days before this leg
    via: tuple[Country, ...] = ()  # layover countries on this leg's transfer day(s);
    # any plan serving the leg must be listed on their pages (coverage gate)

    @property
    def is_transfer(self) -> bool:
        return self.days == 0 or self.country is None

    @property
    def required_mb(self) -> Decimal:
        """This leg's data requirement in provider-convention MB (exact).

        `required_gb` is the same quantity in the GB the user entered; this is
        what feasibility is compared against (see `units`).
        """
        return units.required_mb(self.required_gb)

    @property
    def country_name(self) -> str:
        return self.country.name if self.country else "(transfer)"

    def label(self) -> str:
        if self.is_transfer:
            s = "transfer leg (no destination)"
            if self.transfer_days:
                s += f", {self.transfer_days} transfer day(s)"
            return s
        return (
            f"{self.country_name}: days {self.start_day}–{self.end_day}, "
            f"{self.days} day(s), {_gb(self.required_gb)} GB required"
        )

    def travel_days_label(self) -> str:
        """Human-readable travel-day range for this leg (handles 0-day legs)."""
        if self.days > 0:
            return f"{self.start_day}–{self.end_day}"
        if self.transfer_days > 0:
            a = self.start_day - self.transfer_days
            b = self.start_day - 1
            span = f"{a}–{b}" if a != b else str(a)
            return f"{span} (transfer)"
        return "—"


@dataclass(frozen=True)
class Trip:
    legs: tuple[Leg, ...]
    daily_data_gb: float
    currency: str
    budget: float | None = None  # total budget in `currency`, or None (unbounded)
    transfer_data: float = 0.0   # fraction of the daily need a transfer/flying day uses (0..1)
    notes: tuple[str, ...] = ()  # free-form provenance (e.g. same-day connections)

    @property
    def total_days(self) -> int:
        return sum(leg.days for leg in self.legs)

    @property
    def span_days(self) -> int:
        """Calendar travel days: day 1 to the end of the last leg.

        `total_days` counts charged days only, but a plan's validity has to survive
        the calendar rather than the charge, and transfer days sit inside it. On a
        trip with one transit day the report used to print "31 travel day(s)" and a
        range of 1-31 while its last leg actually ran to day 32.
        """
        return self.total_days + sum(leg.transfer_days for leg in self.legs)

    @property
    def required_gb(self) -> float:
        # Sum of the legs, not total_days * rate: with transfer_data > 0 the legs also
        # carry their charged flying days, and a 0-day leg's share rides on a neighbour.
        return sum(leg.required_gb for leg in self.legs)

    @property
    def required_mb(self) -> Decimal:
        """The trip's total requirement in provider-convention MB (exact Decimal)."""
        return sum((leg.required_mb for leg in self.legs), Decimal(0))

    @property
    def names(self) -> list[str]:
        return [leg.country.name for leg in self.legs if leg.country is not None]

    @property
    def slugs(self) -> list[str]:
        return [leg.country.slug for leg in self.legs if leg.country is not None]

    @property
    def distinct_countries(self) -> list[Country]:
        seen: dict[str, Country] = {}
        for leg in self.legs:
            if leg.country is None:
                continue
            seen.setdefault(leg.country.key, leg.country)
        return list(seen.values())

    def legs_for_slug(self, slug: str) -> list[Leg]:
        return [leg for leg in self.legs if leg.country.slug == slug]

    def to_dict(self) -> dict[str, Any]:
        return {
            "legs": [
                {
                    "country": leg.country.name,
                    "slug": leg.country.slug,
                    "code": leg.country.code,
                    "days": leg.days,
                    "start_day": leg.start_day,
                    "end_day": leg.end_day,
                    "required_gb": _gb(leg.required_gb),
                    "via": [c.name for c in leg.via],
                }
                for leg in self.legs
            ],
            "daily_data_gb": _gb(self.daily_data_gb),
            "transfer_data": _gb(self.transfer_data),
            "notes": list(self.notes),
            "currency": self.currency,
            "budget": _gb(self.budget) if self.budget is not None else None,
            "total_days": self.total_days,
            "span_days": self.span_days,
            "required_gb": _gb(self.required_gb),
            "required_mb": units.mb_number(self.required_mb),
        }


def _gb(v: float | None) -> float | None:
    if v is None:
        return None
    # Avoid spurious float noise (e.g. 0.30000000000000004) for display/JSON.
    return round(float(v), 6)


# ---------------------------------------------------------------------------
# coverage (plan-name scope, for labelling only)
# ---------------------------------------------------------------------------
@dataclass
class Coverage:
    status: str  # "local" | "regional" | "multi" | "unverified" | "partial"
    codes: tuple[str, ...]
    label: str
    note: str = ""


# ---------------------------------------------------------------------------
# strategies
# ---------------------------------------------------------------------------
@dataclass
class StrategyPlan:
    plan: Plan
    legs: tuple[int, ...]      # indices of the itinerary legs this plan serves
    activation_day: int        # travel-day the plan is activated on
    cost: float | None      # in the requested currency (None = not comparable)
    comparable: bool
    assumptions: list[str] = field(default_factory=list)
    url: str | None = None  # provider page URL (filled by the engine)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan.id,
            "plan": self.plan.name,
            "provider": self.plan.provider,
            "serves_legs": list(self.legs),
            "activation_day": self.activation_day,
            "cost": _gb(self.cost),
            "price_comparable": self.comparable,
            # Provenance: the raw API value, the resolved unit and how it was
            # resolved (explicit title unit / documented fallback / unverified),
            # the advertised number, and the normalized allowance (provider
            # convention) the feasibility check actually used. `allowance_mb`
            # is None for unlimited plans and for plans whose unit is
            # unverified.
            "capacity_mb": self.plan.capacity_mb,
            "capacity_unit": self.plan.capacity_unit,
            "unit_basis": self.plan.unit_basis,
            "unit_confidence": self.plan.unit_confidence,
            "unit_note": self.plan.unit_note,
            "advertised_gb": None if self.plan.unlimited else _gb(self.plan.data_gb),
            "allowance_mb": None if (self.plan.unlimited or self.plan.unverified_unit)
            else units.mb_number(self.plan.allowance_mb),
            "assumptions": list(self.assumptions),
            "url": self.url,
        }


@dataclass
class Strategy:
    family: str                 # "local_only" | "whole_trip" | "hybrid"
    plans: tuple[StrategyPlan, ...]
    total_cost: float | None  # in the requested currency (None = not comparable)
    currency: str
    comparable: bool
    meets_data: bool
    validity_ok: bool
    assumptions: list[str] = field(default_factory=list)

    @property
    def purchase_count(self) -> int:
        return len(self.plans)

    def to_dict(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "total_cost": _gb(self.total_cost),
            "currency": self.currency,
            "price_comparable": self.comparable,
            "meets_data": self.meets_data,
            "validity_ok": self.validity_ok,
            "purchases": self.purchase_count,
            "assumptions": list(self.assumptions),
            "plans": [p.to_dict() for p in self.plans],
        }


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------
@dataclass
class Report:
    trip: Trip
    generated_at: str
    source_urls: list[str]
    snapshot_manifest: dict[str, dict[str, Any]]
    fx: dict[str, Any]
    recommended: Strategy | None
    strategies: dict[str, Strategy | None]   # local_only / whole_trip / hybrid
    budget_status: dict[str, Any]
    diagnostics: dict[str, Any]
    totals: dict[str, Any]
    speed_filter_status: dict[str, Any]
    notes: list[str]
    # Cheapest strategy for each feasible number of eSIMs (1 purchase .. one per leg),
    # plus the policy that chose `recommended`. Last, and defaulted: every field before
    # these is required, so adding them here keeps existing constructors working.
    purchase_frontier: list[dict[str, Any]] = field(default_factory=list)
    purchase_policy: dict[str, Any] = field(default_factory=dict)
    # The live strategy behind each ladder row, keyed by purchase count, so the report can
    # spell out what a row would buy. Deliberately absent from to_dict(): it is the same
    # information purchase_frontier already publishes, not a second copy of the answer.
    ladder_strategies: dict[int, Strategy] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "itinerary": self.trip.to_dict(),
            "generated_at": self.generated_at,
            "fx": self.fx,
            "recommended": self.recommended.to_dict() if self.recommended else None,
            "strategies": {
                k: (v.to_dict() if v else None) for k, v in self.strategies.items()
            },
            "budget_status": self.budget_status,
            "purchase_frontier": self.purchase_frontier,
            "purchase_policy": self.purchase_policy,
            "diagnostics": self.diagnostics,
            "totals": self.totals,
            "speed_filter_status": self.speed_filter_status,
            "source_urls": self.source_urls,
            "snapshot_manifest": self.snapshot_manifest,
            "notes": self.notes,
        }
