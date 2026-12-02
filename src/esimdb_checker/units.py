"""Data-unit policy: how a plan's advertised capacity is interpreted.

esimdb.com is a comparison site: it does not sell plans, it links to providers.
The providers sell the plans and quote their GB allowances using the provider
convention, **1 GB = 1024 MB**.

The API hands each plan a raw number (`capacity_mb`) but **no explicit unit
flag**. The number is usually the advertised figure in base-1000 MB ("30 GB"
arrives as 30000, "500 MB" as 500), but the encoding is not guaranteed — some
listings store the bare figure ("30 GB" arrives as 30). The number alone
therefore does not determine the unit, and a magnitude-only rule
(">= 1000 therefore GB") would silently misread a "1500 MB" package as 1.5 GB
(1536 MB), overstating its allowance.

Unit-resolution precedence (also documented in README and ARCHITECTURE):

1. **Explicit source unit** — a structured unit field on the payload, if one
   exists. The folded API observed today does not expose one; if a future
   payload does, it must be wired in here ahead of everything else.
2. **Title-derived unit** — the plan name is the listing's display string and
   states the allowance ("30 GB", "1.5GB", "500 MB", "1 GB/day"). When it
   carries a data quantity, it is authoritative: the unit *and* the advertised
   value come from it. The raw `capacity_mb` is preserved for provenance and
   cross-checked; a mismatch is flagged in `note`, never resolved silently.
3. **Documented provider research** — a curated lookup
   (`PROVIDER_RESEARCH`) keyed by exact (provider, title, raw capacity,
   period) match, applied when the title carries no data quantity. It holds
   only plans whose provider's own public listing states the allowance and
   period for that exact plan; each entry records the source URL, the date
   checked, and the verbatim listing line so every promotion stays
   auditable. A raw value that merely looks like a round number is never a
   reason to add an entry — magnitude alone is never sufficient.
4. **Conservative fallback** — only when the title carries no data quantity
   and no research entry matches:
   - a value below 1000 is read as MB (no provider advertises sub-GB
     allowances in GB);
   - a whole multiple of 1000 is read as GB ("30000" -> 30 GB);
   - anything else is genuinely ambiguous (1500 could be "1500 MB" or
     "1.5 GB") and is retained raw, marked `unverified`, and excluded from
     confirmed recommendations rather than guessed.

The normalized allowance is provider-convention MB: an advertised GB is
rescaled by 1024 ("30 GB" -> 30720 MB); an advertised MB is kept as-is
("1500 MB" -> 1500 MB, never 1536). Every feasibility comparison in the
codebase goes through `interpret_capacity`, so the engine's gate and
`filters.meets_data_need_for_days` share one convention and cannot drift
apart. Arithmetic is exact `Decimal`: no float comparisons, no silent
rounding, one conversion per comparison.

This is an assumption about the units providers advertise, not a guarantee of
what a carrier bills or what a device can use in practice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

#: Provider convention: one advertised GB is 1024 MB.
PROVIDER_GB_TO_MB: int = 1024

#: How the API usually encodes the advertised figure: base-1000 MB.
API_MB_PER_ADVERTISED_GB: int = 1000

#: Normalization factors: advertised unit -> provider-convention MB per unit.
_UNIT_FACTORS: dict[str, Decimal] = {
    "GB": Decimal(PROVIDER_GB_TO_MB),
    "MB": Decimal(1),
    "TB": Decimal(PROVIDER_GB_TO_MB) ** 2,
    "KB": Decimal(1) / Decimal(PROVIDER_GB_TO_MB),
}


@dataclass(frozen=True)
class ProviderResearch:
    """Explicit provider-listing evidence for one ambiguous plan.

    Added only when the provider's own public listing states the data amount
    (and period) for exactly this plan — never on magnitude. `source` is the
    page checked, `fetched` the date it was checked, `quote` the verbatim
    listing line.
    """

    provider_slug: str
    title: str
    capacity_mb: int
    period_days: int
    unit: str
    value: Decimal
    source: str
    fetched: str
    quote: str


PROVIDER_RESEARCH: tuple[ProviderResearch, ...] = (
    # GoMoWorld 7-day single-country plans, observed on the 2026-12-02 folded
    # API: bare destination title, boilerplate activation note, caps
    # 1200/1700/2500. The provider's destination pages (checked 2026-12-03)
    # each state the allowance and period verbatim; the API's period (7) and
    # EUR price (3.99) match the listing in every case.
    ProviderResearch("gomoworld", "China", 1200, 7, "GB", Decimal("1.2"),
                     "https://www.gomoworld.com/en/destinations/China",
                     "2026-12-03", "1.2GB  7-day plan  €3.99"),
    ProviderResearch("gomoworld", "Indonesia", 1700, 7, "GB", Decimal("1.7"),
                     "https://www.gomoworld.com/en/destinations/Indonesia",
                     "2026-12-03", "1.7GB  7-day plan  €3.99"),
    ProviderResearch("gomoworld", "Taiwan", 1700, 7, "GB", Decimal("1.7"),
                     "https://www.gomoworld.com/en/destinations/Taiwan",
                     "2026-12-03", "1.7GB  7-day plan  €3.99"),
    ProviderResearch("gomoworld", "Thailand", 2500, 7, "GB", Decimal("2.5"),
                     "https://www.gomoworld.com/en/destinations/Thailand",
                     "2026-12-03", "2.5GB  7-day plan  €3.99"),
)

_RESEARCH_LOOKUP: dict[tuple[str, str, int, int], ProviderResearch] = {
    (r.provider_slug, r.title, r.capacity_mb, r.period_days): r
    for r in PROVIDER_RESEARCH
}

# A data quantity in a title: digits (optionally decimal), optional space, unit.
# The unit must not be immediately extended by another letter, which rejects
# "kbps"/"mbps"/"gbps" at the regex level; "/s" speeds are rejected below.
_QUANTITY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(gb|tb|mb|kb)(?![a-z])", re.IGNORECASE)

# Speed tokens are data rates, not allowances: the unit is directly followed by
# "ps" (kbps) or "/s" (384kb/s).
_SPEED_TAILS = ("ps", "/s")

# A quantity is per-day when a day marker sits right after it ("1GB/day",
# "0.5 GB a day", "500MB / day") — but not when a number intervenes
# ("30GB/30Days" is a pool with a 30-day period) — or when "daily" sits
# right before it ("1 Day / Daily 500MB").
_PER_DAY_AFTER = re.compile(r"^\s*(?:/\s*|a\s+|per\s+)day", re.IGNORECASE)
_PER_DAY_BEFORE = re.compile(r"daily\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class CapacityInterpretation:
    """How one plan's raw capacity was interpreted, with full provenance.

    `raw_capacity_mb` is the API value, preserved verbatim. `unit`/`unit_text`
    are the resolved unit and the display text it came from (if any).
    `value` is the advertised magnitude in `unit` (per-day for daily-refill
    plans). `basis` records which tier of the precedence won:
    "explicit" (title states the allowance), "inferred" (documented
    magnitude fallback), "researched" (the provider's public listing states
    the allowance for this exact plan; see `PROVIDER_RESEARCH`),
    "unverified" (genuinely ambiguous — retained raw),
    or "unlimited" (capacity_mb == 0). `normalized_mb` is the
    provider-convention MB a feasibility comparison uses; it is None exactly
    when the unit is unverified (and for unlimited, which callers detect via
    `Plan.unlimited` before asking).
    """

    raw_capacity_mb: int
    unit: str | None
    unit_text: str | None
    value: Decimal | None
    basis: str
    confidence: str  # "high" | "medium" | "none"
    normalized_mb: Decimal | None
    note: str


def advertised_gb(capacity_mb: int) -> Decimal:
    """The raw API value as a base-1000 GB display number (30000 -> 30, 500 -> 0.5).

    Retained for display of plans whose unit could not be resolved; it is a
    rendering of the raw number, not an interpretation.
    """
    return Decimal(capacity_mb) / Decimal(API_MB_PER_ADVERTISED_GB)


def required_mb(required_gb: float | str | Decimal) -> Decimal:
    """A user data requirement, in provider-convention MB (exact).

    The user states requirements in GB (e.g. `--daily-data 1.5`); under the
    provider convention 1.5 GB is 1536 MB. Floats are converted through `str`
    so the decimal the user actually entered is multiplied, not its nearest
    binary approximation.
    """
    return Decimal(str(required_gb)) * PROVIDER_GB_TO_MB


def mb_number(value: Decimal) -> int | float:
    """Render an exact MB amount as JSON-friendly: int when whole, else float."""
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def parse_capacity_quantities(name: str) -> list[tuple[Decimal, str, str, bool]]:
    """Data quantities stated in a title, in order of appearance.

    Returns (value, unit, text, per_day) tuples. Speed tokens ("128 Kbps",
    "384kb/s") are rejected, as are unit tokens that are part of a longer word.
    A quantity is per-day when a day marker is adjacent after it or "daily"
    sits directly before it — never when a number intervenes ("30GB/30Days").
    """
    out: list[tuple[Decimal, str, str, bool]] = []
    for m in _QUANTITY_RE.finditer(name):
        tail = name[m.end(): m.end() + 2].lower()
        if tail.startswith(_SPEED_TAILS):
            continue
        per_day = (
            _PER_DAY_AFTER.match(name[m.end(): m.end() + 12]) is not None
            or _PER_DAY_BEFORE.search(name[max(0, m.start() - 8): m.start()]) is not None
        )
        out.append(
            (Decimal(m.group(1)), m.group(2).upper(), m.group(0).strip(), per_day)
        )
    return out


def _api_consistent(capacity_mb: int, value: Decimal, unit: str) -> bool:
    """Whether the raw API value plausibly encodes the stated quantity.

    The API usually stores the advertised figure in base-1000 MB
    (1.5 GB -> 1500, 30 GB -> 30000, 500 MB -> 500); some listings store the
    bare figure (30 GB -> 30); a few state binary GB (0.6 GB -> 614).
    """
    raw = Decimal(capacity_mb)
    if value == raw:
        return True
    if value * Decimal(API_MB_PER_ADVERTISED_GB) == raw:
        return True
    if unit in ("GB", "TB") and int(value * _UNIT_FACTORS[unit]) == capacity_mb:
        return True
    return False


def _choose(candidates: list[tuple[Decimal, str, str, bool]],
            capacity_mb: int) -> tuple[Decimal, str, str, bool]:
    """Pick the candidate to trust: prefer one the raw API value corroborates."""
    for cand in candidates:
        if _api_consistent(capacity_mb, cand[0], cand[1]):
            return cand
    return candidates[0]


def interpret_capacity(
    capacity_mb: int, name: str, data_cap_per: str | None = None,
    *, provider_slug: str | None = None, period_days: int | None = None
) -> CapacityInterpretation:
    """Interpret a plan's raw capacity into a provider-convention allowance.

    See the module docstring for the precedence: explicit source unit, then the
    title's stated allowance, then the documented provider-research tier,
    then a conservative documented fallback that never silently rescales a
    value that could plausibly be MB. `provider_slug` and `period_days`
    (optional) enable the research tier: an exact (provider, title, capacity,
    period) match in `PROVIDER_RESEARCH` resolves the unit from the
    provider's stated listing. Without them the behaviour is exactly the
    title + fallback + unverified policy.
    """
    if capacity_mb == 0:
        return CapacityInterpretation(
            raw_capacity_mb=0, unit=None, unit_text=None, value=None,
            basis="unlimited", confidence="high", normalized_mb=None,
            note="capacity_mb=0 is the API's unlimited marker; no unit needed",
        )

    candidates = parse_capacity_quantities(name)

    if candidates and data_cap_per == "day":
        # Daily-refill: capacity_mb is the per-day amount. Prefer a quantity the
        # title states per day; otherwise take the unit from the title and the
        # per-day magnitude from the API's base-1000 encoding of capacity_mb.
        per_day = [c for c in candidates if c[3]]
        if per_day:
            value, unit, text, _ = per_day[0]
            normalized = value * _UNIT_FACTORS[unit]
            if _api_consistent(capacity_mb, value, unit):
                return CapacityInterpretation(
                    capacity_mb, unit, text, value, "explicit", "high", normalized,
                    f"title states {text}; consistent with capacity_mb={capacity_mb}",
                )
            return CapacityInterpretation(
                capacity_mb, unit, text, value, "explicit", "medium", normalized,
                f"title states {text}; differs from capacity_mb={capacity_mb} "
                "- title is authoritative",
            )
        value, unit, text, _ = _choose(candidates, capacity_mb)
        per_day_value = (
            Decimal(capacity_mb) / Decimal(API_MB_PER_ADVERTISED_GB)
            if unit in ("GB", "TB") else Decimal(capacity_mb)
        )
        return CapacityInterpretation(
            capacity_mb, unit, text, per_day_value, "inferred", "medium",
            per_day_value * _UNIT_FACTORS[unit],
            f"title states {text} but no per-day figure; per-day value taken from "
            f"capacity_mb={capacity_mb} (API base-1000 encoding), unit from title",
        )

    if candidates:
        value, unit, text, _ = _choose(candidates, capacity_mb)
        normalized = value * _UNIT_FACTORS[unit]
        if _api_consistent(capacity_mb, value, unit):
            return CapacityInterpretation(
                capacity_mb, unit, text, value, "explicit", "high", normalized,
                f"title states {text}; consistent with capacity_mb={capacity_mb}",
            )
        return CapacityInterpretation(
            capacity_mb, unit, text, value, "explicit", "medium", normalized,
            f"title states {text}; differs from capacity_mb={capacity_mb} "
            "- title is authoritative",
        )

    # No data quantity in the title (or it was malformed). First the
    # documented provider-research tier: an exact (provider, title, capacity,
    # period) match resolves the plan from the provider's own stated listing.
    if provider_slug is not None and period_days is not None:
        hit = _RESEARCH_LOOKUP.get((provider_slug, name, capacity_mb, period_days))
        if hit is not None:
            normalized = hit.value * _UNIT_FACTORS[hit.unit]
            daily = data_cap_per == "day"
            return CapacityInterpretation(
                capacity_mb, hit.unit, None, hit.value, "researched", "high",
                normalized,
                f"no unit in title; provider listing ({hit.source}, fetched "
                f"{hit.fetched}) states {hit.quote!r} for this exact plan "
                f"(period {hit.period_days} days); allowance rescaled at 1024"
                + (" per day (daily-refill plan)" if daily else ""),
            )

    # Then the documented, conservative magnitude fallback.
    if capacity_mb < API_MB_PER_ADVERTISED_GB:
        return CapacityInterpretation(
            capacity_mb, "MB", None, Decimal(capacity_mb), "inferred", "medium",
            Decimal(capacity_mb),
            f"no unit in title; {capacity_mb} is below 1000, read as MB "
            "(sub-GB allowances are advertised in MB)",
        )
    if capacity_mb % API_MB_PER_ADVERTISED_GB == 0:
        value = Decimal(capacity_mb) / Decimal(API_MB_PER_ADVERTISED_GB)
        return CapacityInterpretation(
            capacity_mb, "GB", None, value, "inferred", "medium",
            value * _UNIT_FACTORS["GB"],
            f"no unit in title; {capacity_mb} is a whole number of GB, read as GB",
        )
    return CapacityInterpretation(
        capacity_mb, None, None, None, "unverified", "none", None,
        f"no unit in title and {capacity_mb} is neither below 1000 (MB) nor a whole "
        "multiple of 1000 (GB); retained raw, data feasibility unverified",
    )
