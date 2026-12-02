"""Provider-research tier: auditable promotion of ambiguous-unit plans.

Fixtures reproduce the ambiguous patterns observed in the live 2026-12-02
cache (asia-2026-remaining diagnostics: 33 unverified plans, 15 unique):

- **GoMoWorld** 7-day single-country plans: bare destination titles,
  boilerplate activation notes, caps 1200/1700/2500. The provider's own
  destination pages state each allowance verbatim ("1.2GB  7-day plan
  €3.99" ...), and the API's period (7) and EUR price (3.99) match the
  listing in every case — so these four plans are promoted through
  ``units.PROVIDER_RESEARCH`` (basis "researched").
- **GigSky** daily plans: bare destination titles, cap 3500 across
  1/3/7/15-day variants (daily-refill for 3/7/15). The provider site is
  client-rendered; its static content only carries unlimited-plan
  throttling thresholds ("Unlimited plans will slow after X GB per day"),
  which is not an allowance statement for these plans — unverified.
- **Tripuck** "Pay-as-you-go" plans: odd caps (3070-5450), period 0. The
  provider site is behind a Cloudflare challenge — unverified.

All tests are offline: the e2e case mocks the folded-API route with a
synthetic payload shaped like the observed rows.
"""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
import respx
from conftest import (
    build_plan_entry,
    build_plans_payload,
    make_provider,
    mock_geo_routes,
    mock_plans_route,
)

from esimdb_checker import units
from esimdb_checker.itinerary import build_trip
from esimdb_checker.models import Country
from esimdb_checker.recommend import RecommendationEngine
from esimdb_checker.report import render_console

ES = Country(code="ES", name="Spain", slug="spain", region="europe")

# Provider records shaped like the live 2026-12-02 payload (real slugs).
GW = make_provider("gw", "GoMoWorld", "gomoworld", 100)
GS = make_provider("gs", "GigSky", "gigsky", 100)
TP = make_provider("tp", "Tripuck eSIM", "tripuck", 100)

# The verbatim boilerplate note observed on the GoMoWorld rows.
GW_NOTE = ("Purchase your plan ahead of time and activate it whenever you "
           "like; the time limit starts only upon activation.")


def _entry(pid, provider, cap_mb, period, usd, name, **kw):
    return build_plan_entry(
        plan_id=pid, provider=provider, name=name, capacity_mb=cap_mb,
        period_days=period, prices={"USD": usd, "EUR": usd - 1.0}, **kw)


def _engine(tmp_path) -> RecommendationEngine:
    return RecommendationEngine(httpx.Client(timeout=5), tmp_path, use_cache=False,
                                activate_lead_days=0)


# --------------------------------------------------------------------------
# unit level: the research tier resolves exactly the evidenced plans
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("cap", "title", "expected"),
    [(1200, "China", Decimal("1.2")),
     (1700, "Indonesia", Decimal("1.7")),
     (1700, "Taiwan", Decimal("1.7")),
     (2500, "Thailand", Decimal("2.5"))],
)
def test_gomoworld_plans_are_promoted_by_their_provider_listing(cap, title, expected):
    r = units.interpret_capacity(cap, title, None,
                                 provider_slug="gomoworld", period_days=7)
    assert r.basis == "researched"
    assert r.unit == "GB"
    assert r.value == expected
    assert r.normalized_mb == expected * 1024
    assert r.confidence == "high"


@pytest.mark.parametrize(
    ("cap", "title", "slug", "period"),
    [
        # No provider identity -> no research possible.
        (1200, "China", None, 7),
        # A different provider with an identical row must not inherit the
        # evidence.
        (1200, "China", "alphasim", 7),
        # The evidence is plan-specific: wrong period, wrong title, wrong
        # value. (A title that states its own quantity is handled by the
        # title tier, not by research — covered in test_data_units.)
        (1200, "China", "gomoworld", 3),
        (1200, "china", "gomoworld", 7),
        (1201, "China", "gomoworld", 7),
        # Unknown period (0) never matches a verified 7-day plan.
        (1700, "Taiwan", "gomoworld", 0),
    ],
)
def test_research_never_fires_without_an_exact_match(cap, title, slug, period):
    r = units.interpret_capacity(cap, title, None,
                                 provider_slug=slug, period_days=period)
    assert r.basis == "unverified"
    assert r.normalized_mb is None
    assert r.value is None


def test_research_without_slug_or_period_is_the_old_behaviour():
    """Back-compat: callers that don't pass identity never see the tier."""
    r = units.interpret_capacity(1200, "China", None)
    assert r.basis == "unverified"


def test_research_entries_carry_auditable_evidence():
    keys = set()
    for e in units.PROVIDER_RESEARCH:
        assert e.source.startswith("https://")
        assert len(e.fetched) == 10 and e.fetched[4] == "-" and e.fetched[7] == "-"
        assert "GB" in e.quote and "day" in e.quote
        assert e.value > 0
        key = (e.provider_slug, e.title, e.capacity_mb, e.period_days)
        assert key not in keys, "duplicate research key"
        keys.add(key)


# --------------------------------------------------------------------------
# the two patterns with NO explicit evidence stay unverified
# --------------------------------------------------------------------------
def test_gigsky_bare_name_3500_stays_unverified():
    # 3500 is neither < 1000 nor a whole multiple of 1000, and the provider
    # page carries no allowance statement for these plans.
    for dcp, period in ((None, 1), ("day", 3), ("day", 7), ("day", 15)):
        r = units.interpret_capacity(3500, "Asia Pacific", dcp,
                                     provider_slug="gigsky", period_days=period)
        assert r.basis == "unverified"
        assert r.normalized_mb is None


def test_tripuck_pay_as_you_go_odd_caps_stay_unverified():
    for cap, title in ((3070, "China Pay-as-you-go"),
                       (3140, "Taiwan Pay-as-you-go"),
                       (5090, "Thailand Pay-as-you-go"),
                       (5200, "Vietnam Pay-as-you-go"),
                       (5450, "Indonesia Pay-as-you-go")):
        r = units.interpret_capacity(cap, title, None,
                                     provider_slug="tripuck", period_days=0)
        assert r.basis == "unverified", f"{title} {cap}"
        assert r.normalized_mb is None


# --------------------------------------------------------------------------
# end to end: the observed payload shape, offline
# --------------------------------------------------------------------------
def _observed_payload() -> dict:
    """A synthetic folded-API payload shaped like the 2026-12-02 rows."""
    entries = [
        # GoMoWorld: bare destination names, boilerplate note, odd caps.
        _entry("gw-cn", GW, 1200, 7, 4.99, "China", notes=GW_NOTE),
        _entry("gw-id", GW, 1700, 7, 4.99, "Indonesia", notes=GW_NOTE),
        _entry("gw-tw", GW, 1700, 7, 4.99, "Taiwan", notes=GW_NOTE),
        _entry("gw-th", GW, 2500, 7, 4.99, "Thailand", notes=GW_NOTE),
        # GigSky: bare names, 3500, 1-day pool + 3/7/15-day daily-refill.
        _entry("gs-1", GS, 3500, 1, 3.49, "Asia Pacific"),
        _entry("gs-3", GS, 3500, 3, 10.49, "Asia Pacific", data_cap_per="day"),
        _entry("gs-7", GS, 3500, 7, 24.49, "Asia Pacific", data_cap_per="day"),
        _entry("gs-15", GS, 3500, 15, 44.99, "Asia Pacific", data_cap_per="day"),
        # Tripuck: pay-as-you-go, odd caps, unknown period.
        _entry("tp-id", TP, 5450, 0, 5.0, "Indonesia Pay-as-you-go",
               pay_as_you_go=True),
    ]
    return build_plans_payload(entries)


def test_observed_patterns_end_to_end(tmp_path):
    trip = build_trip([(ES, 2, 0)], daily_data_gb=0.5, currency="USD")
    payload = _observed_payload()

    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        mock_plans_route(router, "spain", payload)
        engine = _engine(tmp_path)
        engine.load(trip)
        report = engine.recommend(trip)

    # The GoMoWorld plans are the only data-feasible picks: 1.2 GB
    # (1228.8 MB) and 1.7 GB (1740.8 MB) both cover 2 x 0.5 GB (1024 MB),
    # and their 7-day period covers the trip. The recommendation must come
    # from the researched set, with the promoted unit, not a guess.
    assert report.recommended is not None
    pick = report.recommended.plans[0]
    assert pick.plan.provider_slug == "gomoworld"
    assert pick.plan.id in ("gw-cn", "gw-id")
    assert pick.plan.unit_basis == "researched"
    assert pick.plan.unverified_unit is False

    # Every GoMoWorld plan resolved through the research tier, at the
    # provider-stated value (rescaled 1024), while the other two patterns
    # stayed unverified.
    for pid, expected in (("gw-cn", Decimal("1.2")),
                          ("gw-id", Decimal("1.7")),
                          ("gw-tw", Decimal("1.7")),
                          ("gw-th", Decimal("2.5"))):
        p = engine.plan_by_id[pid]
        assert p.unit_basis == "researched"
        assert p.allowance_mb == expected * 1024
    assert all(engine.plan_by_id[pid].unverified_unit
               for pid in ("gs-1", "gs-3", "gs-7", "gs-15", "tp-id"))

    # The other two patterns remain unverified and are surfaced, not silent:
    # 4 GigSky variants + 1 Tripuck plan, and no GoMoWorld plan among them.
    diags = report.diagnostics
    assert diags["unverified_unit_excluded_total"] == 5
    names = {e["name"] for e in diags["unverified_unit_excluded"]}
    assert names == {"Asia Pacific", "Indonesia Pay-as-you-go"}
    assert all(e["provider"] != "GoMoWorld"
               for e in diags["unverified_unit_excluded"])

    console = render_console(report, verbose=True)
    assert "Asia Pacific" in console  # the unverified list is still shown
