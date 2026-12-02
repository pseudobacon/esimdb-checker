"""Speed-cap detection (required strict filter) + basic purchasability sanity.

Requirement: plans with speed caps MUST be filtered out, and the reason must be
recorded in the report. We detect speed caps from three independent signals so
that a plan hidden by the site's own "Hide plans with speed caps" toggle is also
caught here:

  1. structured field  `speedLimit` (Mbps)          -> explicit cap
  2. structured field  `reducedSpeed` (kbps)        -> throttled after cap
  3. structured flag   `possibleThrottling`         -> site "possible slowdowns"
  4. plan name / notes  throttling text (strong)    -> e.g. "384kbps after cap",
                                                       "then 50kbps", "throttled"
"""

from __future__ import annotations

import html
import re

from . import units
from .models import Plan

# Strong throttling text patterns (applied to lowercased name + notes).
_TEXT_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("throttling word", re.compile(r"\bthrottl\w*|throttl\w*|degrad\w*|slowdown\w*\b", re.I)),
    ("speed unit after cap", re.compile(r"\b\d+\s*(kbps|kb/s|kbps/s|mbps|mb/s)\b", re.I)),
    ("kbps/kb-s token", re.compile(r"\b(kbps|kb/s|kbps)\b", re.I)),
    ("explicit 'after cap' phrasing", re.compile(r"\bafter\s+(the\s+)?cap\b", re.I)),
    ("then <speed> phrasing", re.compile(r"\bthen\s+\d+\s*(kbps|mbps|kb/s|mb/s)\b", re.I)),
    ("reduced/slower phrasing", re.compile(r"\b(reduced|slower|slowed|slowness)\b", re.I)),
]


def _fmt_speed_mbps(v: float) -> str:
    return f"{int(v)} Mbps" if float(v).is_integer() else f"{v} Mbps"


def _fmt_speed_kbps(v: float) -> str:
    if v >= 1000:
        mbps = v / 1000
        return f"{int(mbps)} Mbps" if float(mbps).is_integer() else f"{mbps} Mbps"
    return f"{int(v)} kbps"


def speed_cap_reasons(plan: Plan) -> list[str]:
    reasons: list[str] = []
    if plan.speed_limit is not None:
        reasons.append(f"explicit speed limit: {_fmt_speed_kbps(plan.speed_limit)}")
    if plan.reduced_speed is not None:
        reasons.append(f"speed reduced to {_fmt_speed_kbps(plan.reduced_speed)} after cap")
    if plan.possible_throttling:
        reasons.append("site 'possible slowdowns' flag (possibleThrottling)")

    text = html.unescape(plan.name) + " " + (plan.notes or "")
    for label, pattern in _TEXT_PATTERNS:
        m = pattern.search(text)
        if m:
            snippet = m.group(0).strip()
            reasons.append(f"throttling text: '{snippet}' ({label})")
    # de-duplicate, preserve order
    seen: set[str] = set()
    out: list[str] = []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def has_speed_cap(plan: Plan) -> bool:
    return bool(speed_cap_reasons(plan))


def speed_cap_signals(plan: Plan) -> tuple[list[str], list[str]]:
    """Split the evidence into ``(always_throttled, after_allowance)``.

    ``reducedSpeed`` is the site's own "reduced speed after the cap" field, so a plan
    whose only signal is that gets its full allowance at full speed and is throttled
    afterwards. ``speedLimit`` and ``possibleThrottling`` say no such thing - they
    describe a plan limited (or possibly limited) from the first byte - so any one of
    them makes the plan always-throttled, whatever else it carries. Text evidence alone
    proves nothing about *when* the throttle starts, so it is treated as
    always-throttled rather than given the benefit of the doubt.
    """
    hard: list[str] = []
    after: list[str] = []
    if plan.speed_limit is not None:
        hard.append(f"explicit speed limit: {_fmt_speed_kbps(plan.speed_limit)}")
    if plan.possible_throttling:
        hard.append("site 'possible slowdowns' flag (possibleThrottling)")
    if plan.reduced_speed is not None:
        after.append(f"speed reduced to {_fmt_speed_kbps(plan.reduced_speed)} after cap")
    if hard:
        return speed_cap_reasons(plan), []
    if not after:
        # No structured after-cap field: text alone cannot prove the wait.
        return speed_cap_reasons(plan), []
    return [], after


def always_throttled(plan: Plan) -> bool:
    """Throttled from the first byte (or possibly so) - never a usable allotment."""
    hard, _after = speed_cap_signals(plan)
    return bool(hard)


def after_allowance_cap(plan: Plan) -> bool:
    """Full-speed allowance, then a throttle once it is spent."""
    _hard, after = speed_cap_signals(plan)
    return bool(after)


def after_cap_phrase(plan: Plan) -> str | None:
    """'128 kbps after the allowance' - for use inside a sentence."""
    if not after_allowance_cap(plan):
        return None
    return f"{_fmt_speed_kbps(plan.reduced_speed)} after the allowance"


def speed_cap_label(plan: Plan) -> str | None:
    """One-clause warning for a plan shown in a recommendation despite a cap."""
    phrase = after_cap_phrase(plan)
    if phrase:
        return f"then {phrase}"
    if plan.speed_limit is not None:
        return f"speed limited to {_fmt_speed_kbps(plan.speed_limit)} from first use"
    if plan.possible_throttling:
        return "possible throttling (site flag)"
    return "possible throttling (plan text)" if speed_cap_reasons(plan) else None


def purchasable(plan: Plan) -> tuple[bool, list[str]]:
    """Basic sanity for a real purchase. Returns (ok, caveats).

    A plan is purchasable if it lists at least one positive price (in any
    currency). USD is not required: ranking falls back to FX for non-USD plans.
    """
    caveats: list[str] = []
    if not plan.prices:
        return False, ["no price listed (not purchasable)"]
    has_positive = any((v is not None and v > 0) for v in plan.prices.values())
    if not has_positive:
        caveats.append("no positive price found")
    if plan.new_user_only:
        caveats.append("new-user-only offer (may not apply)")
    if plan.pay_as_you_go:
        caveats.append("pay-as-you-go plan (not a fixed allotment)")
    if plan.has_ads:
        caveats.append("may include ads (hasAds)")
    if not has_positive:
        return False, caveats
    return True, caveats


def meets_data_need_for_days(
    plan: Plan, data_gb: float, days: int, daily_data_gb: float | None = None
) -> bool:
    """Whether `plan` can deliver at least `data_gb` (GB) over `days`.

    `data_gb` is the *total* requirement in the same GB the user entered. Both
    the plan's allowance and the requirement are normalized to
    provider-convention MB via `units` (1 advertised GB = 1024 MB) and compared
    with exact Decimal arithmetic — this must never drift from the engine's
    `_data_feasible` gate; both read the same `Plan.allowance_mb` /
    `Plan.daily_cap_mb` interpretation. Plans whose unit could not be resolved
    (unverified) fail here rather than being guessed at.

    Daily-cap plans are gated **per day**, not just in total — the engine's own
    rule: its `_data_feasible` compares `daily_cap_mb` against the trip's daily
    target, which is the worst day's requirement (charged days need exactly the
    daily rate, transfer days less), so a refill plan's total allowance
    (`cap × period`) is never a substitute. Pass `daily_data_gb` to enforce that
    rule here. Without it the per-day requirement is the average `data_gb /
    days`, which makes the total check equivalent to the per-day check only
    when the need accrues uniformly across exactly `days` days; a concentrated
    need over fewer days (or a `days` count taken from the plan's period
    instead of the itinerary) can pass the total check while the daily cap is
    still too small — callers with a trip in hand should pass the daily rate.
    """
    if plan.unlimited:
        return True
    need_mb = units.required_mb(data_gb)
    if plan.is_daily_refill():
        # Per-day cap, rescaled once, over the days the plan is active.
        per_day = plan.daily_cap_mb
        if per_day is None:
            return False
        if per_day * max(days, 1) < need_mb:
            return False
        if daily_data_gb is not None and per_day < units.required_mb(daily_data_gb):
            return False
        return True
    allowance = plan.allowance_mb
    return allowance is not None and allowance >= need_mb
