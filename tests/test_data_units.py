"""Data-unit policy: name-derived units, the provider convention, and feasibility.

The API gives each plan a raw number (`capacity_mb`) and no explicit unit flag.
The unit is resolved by precedence: an explicit source unit (none in the current
payload), then the allowance stated in the plan's title (the listing's display
string, authoritative), then a documented conservative fallback that never
silently rescales a value that could plausibly be MB.

Regression cover for two real problems:

1. An inconsistency: the engine once gated on one unit convention while the
   report labels and `filters.meets_data_need_for_days` used another, so the
   same plan and the same need were simultaneously big enough and too small.

2. An unsafe magnitude heuristic: ">= 1000 therefore GB" rescaled a "1500 MB"
   package to 1.5 GB (1536 MB), overstating its allowance by 36 MB. Such a
   value is now genuinely ambiguous without title evidence: it is retained raw,
   marked unverified, and excluded from confirmed recommendations.

The provider convention (1 advertised GB = 1024 MB) is unchanged and remains
correct for feasibility; only the unit *resolution* improved.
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

from esimdb_checker import filters, units
from esimdb_checker.itinerary import build_trip
from esimdb_checker.models import Country, Plan, _gb_label
from esimdb_checker.recommend import RecommendationEngine
from esimdb_checker.report import render_console

ES = Country(code="ES", name="Spain", slug="spain", region="europe")
A = make_provider("A", "AlphaSim", "alphasim", 300)


def _plan(**kw) -> Plan:
    base = dict(id="p", name="Test plan", provider="A", provider_slug="a",
                capacity_mb=10000, period_days=30, prices={"USD": 50.0})
    base.update(kw)
    return Plan(**base)


def _engine(tmp_path) -> RecommendationEngine:
    # activate_lead_days=0 keeps these tests about capacity, not about the lead-in day
    # shifting a plan's validity window off the end of the trip.
    return RecommendationEngine(httpx.Client(timeout=5), tmp_path, use_cache=False,
                                activate_lead_days=0)


def _entry(pid, cap_mb, period, usd, **kw):
    return build_plan_entry(plan_id=pid, provider=A, name=kw.pop("name", f"{pid}"),
                            capacity_mb=cap_mb, period_days=period,
                            prices={"USD": usd}, **kw)


# --------------------------------------------------------------------------
# the convention itself
# --------------------------------------------------------------------------
def test_the_provider_convention_is_1024():
    assert units.PROVIDER_GB_TO_MB == 1024
    assert units.required_mb(1) == Decimal(1024)


def test_required_mb_uses_the_provider_convention():
    assert units.required_mb(1.5) == Decimal(1536)     # 1.5 GB/day -> 1536 MB/day
    assert units.required_mb(1.0) == Decimal(1024)
    assert units.required_mb("28.0") == Decimal(28672)


# --------------------------------------------------------------------------
# title-derived units: the explicit source wins over any magnitude heuristic
# --------------------------------------------------------------------------
@pytest.mark.parametrize("raw, name, expected_unit, expected_mb", [
    (1500, "1500 MB package", "MB", "1500"),      # must NOT become 1.5 GB (1536)
    (1500, "1.5 GB", "GB", "1536"),
    (30000, "30 GB", "GB", "30720"),
    (30, "30 GB", "GB", "30720"),                  # raw value stored bare: title wins
    (500, "500 MB", "MB", "500"),
    (1000, "1GB", "GB", "1024"),
    (614, "0.6 GB", "GB", "614.4"),
    (1000000, "1 TB", "TB", str(1024 * 1024)),
    (384, "384 KB", "KB", "0.375"),
])
def test_explicit_title_unit_is_authoritative(raw, name, expected_unit, expected_mb):
    """When the listing states the unit, the magnitude heuristic never runs."""
    it = units.interpret_capacity(raw, name)
    assert it.unit == expected_unit
    assert it.basis == "explicit"
    assert it.normalized_mb == Decimal(expected_mb)
    assert it.raw_capacity_mb == raw                     # the API value is preserved


def test_explicit_unit_precedence_over_magnitude():
    """The same raw number, two different titles: the title decides, not the size."""
    as_mb = units.interpret_capacity(1500, "China 1500 MB / 7 Days")
    as_gb = units.interpret_capacity(1500, "China 1.5 GB / 7 Days")
    assert as_mb.normalized_mb == Decimal(1500)
    assert as_gb.normalized_mb == Decimal(1536)
    assert as_mb.note != as_gb.note


def test_unlimited_marker_needs_no_unit():
    it = units.interpret_capacity(0, "Fully Unlimited 5G")
    assert it.basis == "unlimited"
    assert it.unit is None
    assert it.normalized_mb is None


# --------------------------------------------------------------------------
# title parsing: common formats, and the things that must not be parsed
# --------------------------------------------------------------------------
def test_common_title_formats_parse():
    assert units.parse_capacity_quantities("30GB/30Days") == [
        (Decimal(30), "GB", "30GB", False)]
    assert units.parse_capacity_quantities("eSIM 1.5GB 7Days") == [
        (Decimal("1.5"), "GB", "1.5GB", False)]
    assert units.parse_capacity_quantities("China_1GB_7DAYs") == [
        (Decimal(1), "GB", "1GB", False)]
    assert units.parse_capacity_quantities("1 Day / Daily 500MB") == [
        (Decimal(500), "MB", "500MB", True)]
    assert units.parse_capacity_quantities("China, 0.6 GB a day, 3 days") == [
        (Decimal("0.6"), "GB", "0.6 GB", True)]
    # A pool with a 30-day period is NOT per-day even though "Days" follows.
    q = units.parse_capacity_quantities("Europe 20GB/10Days")
    assert q and q[0][3] is False


def test_speed_tokens_are_not_data_quantities():
    assert units.parse_capacity_quantities("10GB then 384kbps after cap") == [
        (Decimal(10), "GB", "10GB", False)]
    assert units.parse_capacity_quantities("128 Kbps flat") == []
    assert units.parse_capacity_quantities("384kb/s max speed") == []
    assert units.parse_capacity_quantities("Unlimited 5G coverage") == []


def test_malformed_or_unknown_unit_text_is_flagged_not_guessed():
    # No number + unit in the title: the raw value is retained, marked unverified.
    for name in ("China", "1500 units of data", "GB 1500", "Data pack 1500"):
        it = units.interpret_capacity(1500, name)
        assert it.basis == "unverified", name
        assert it.unit is None
        assert it.normalized_mb is None
        assert it.raw_capacity_mb == 1500               # never rewritten


# --------------------------------------------------------------------------
# the conservative fallback (only when the title carries no quantity)
# --------------------------------------------------------------------------
def test_fallback_sub_1000_is_mb():
    it = units.interpret_capacity(86, "Asia Pacific")
    assert (it.unit, it.basis) == ("MB", "inferred")
    assert it.normalized_mb == Decimal(86)


def test_fallback_whole_thousand_is_gb():
    it = units.interpret_capacity(30000, "BEST ASIA")
    assert (it.unit, it.basis) == ("GB", "inferred")
    assert it.normalized_mb == Decimal(30720)
    it1 = units.interpret_capacity(1000, "China Daily")
    assert it1.normalized_mb == Decimal(1024)


def test_fallback_ambiguous_value_is_not_silently_rescaled():
    """1500 with no unit evidence could be '1500 MB' or '1.5 GB': no guess."""
    it = units.interpret_capacity(1500, "China")
    assert it.basis == "unverified"
    assert it.normalized_mb is None
    assert "unverified" in it.note
    # and a plan built from it is infeasible on data, by both gates
    p = _plan(capacity_mb=1500, name="China")
    assert p.unverified_unit is True
    assert p.allowance_mb is None
    assert filters.meets_data_need_for_days(p, 1.0, 1) is False


def test_plan_properties_expose_the_interpretation():
    p = _plan(capacity_mb=1500, name="1.5 GB")
    assert p.capacity_mb == 1500                 # raw value preserved
    assert p.capacity_unit == "GB"
    assert p.unit_basis == "explicit"
    assert p.unit_confidence == "high"
    assert "1.5 GB" in p.unit_note
    assert p.allowance_mb == Decimal(1536)
    assert p.capacity_label() == "1.5 GB"

    p_mb = _plan(capacity_mb=1500, name="1500 MB")
    assert p_mb.capacity_label() == "1500 MB"    # not "1.5 GB"
    assert p_mb.data_gb == 1.5

    p_unv = _plan(capacity_mb=1500, name="China")
    assert p_unv.capacity_label() == "1500 (unit unverified)"


# --------------------------------------------------------------------------
# daily-refill plans
# --------------------------------------------------------------------------
def test_daily_refill_uses_the_per_day_figure():
    it = units.interpret_capacity(1000, "China 1 GB/day / 3 Days", data_cap_per="day")
    assert (it.unit, it.basis, it.value) == ("GB", "explicit", Decimal(1))
    assert it.normalized_mb == Decimal(1024)


def test_daily_refill_with_only_a_total_in_the_title():
    """Title states the total; the per-day magnitude comes from the API encoding,
    the unit from the title."""
    it = units.interpret_capacity(1000, "China 5GB Unlimited eSIM · 5 days",
                                  data_cap_per="day")
    assert it.unit == "GB"
    assert it.normalized_mb == Decimal(1024)     # 1000 base-1000 MB/day -> 1024 MB/day
    assert it.basis == "inferred"


def test_daily_refill_label_and_cap():
    p = _plan(capacity_mb=1500, name="1.5 GB/day", data_cap_per="day")
    assert p.daily_cap_mb == Decimal(1536)
    assert p.capacity_label() == "1.5 GB/day"
    assert p.data_cap_label() == "up to 1.5 GB/day"
    assert p.daily_cap_gb == 1.5


# --------------------------------------------------------------------------
# concentrated usage: the daily cap is gated per day, never in total
# --------------------------------------------------------------------------
def test_daily_cap_is_gated_per_day_not_in_total(tmp_path):
    """10 GB over 5 days (2 GB/day). A 1 GB/day refill plan holds 30 GB in total —
    far more than enough — but cannot deliver 2 GB on any single day: rejected.
    The engine's check is per day, independent of the total."""
    trip = build_trip([(ES, 5, 0)], daily_data_gb=2.0, currency="USD")
    assert trip.required_mb == Decimal(10240)
    slow = _plan(capacity_mb=1000, name="Spain Daily 1GB", data_cap_per="day")
    fast = _plan(capacity_mb=3000, name="Spain Daily 3GB", data_cap_per="day")
    # the slow plan's TOTAL allowance clears the trip's need ...
    assert slow.daily_cap_mb * slow.period_days >= trip.required_mb
    # ... yet its daily cap is under the worst day's requirement
    engine = _engine(tmp_path)
    assert engine._data_feasible(slow, [trip.legs[0]], 2.0) is False
    assert engine._data_feasible(fast, [trip.legs[0]], 2.0) is True
    # and both gates agree on the concentrated need when the daily rate is given
    assert filters.meets_data_need_for_days(slow, 10.0, 5, daily_data_gb=2.0) is False
    assert filters.meets_data_need_for_days(fast, 10.0, 5, daily_data_gb=2.0) is True


def test_meets_data_need_enforces_the_daily_requirement_when_given():
    """The filter's aggregate alone (cap x days >= total) is not a substitute for
    the per-day gate: with the daily rate supplied, a total-sufficient,
    daily-insufficient refill plan fails even against its full 30-day period."""
    p = _plan(capacity_mb=1000, name="Spain Daily 1GB", data_cap_per="day")
    # 10 GB total; 1024 x 30 = 30720 MB clears it ...
    assert filters.meets_data_need_for_days(p, 10.0, 30) is True
    # ... but 2 GB/day cannot be delivered from a 1 GB/day cap.
    assert filters.meets_data_need_for_days(p, 10.0, 30, daily_data_gb=2.0) is False
    # ... while 1 GB/day is.
    assert filters.meets_data_need_for_days(p, 10.0, 30, daily_data_gb=1.0) is True
    # Pool plans are unaffected by the daily parameter.
    pool = _plan(capacity_mb=30000, name="Spain 30GB/30Days")
    assert filters.meets_data_need_for_days(pool, 10.0, 5, daily_data_gb=2.0) is True


# --------------------------------------------------------------------------
# the raw source value is preserved; labels never misstate
# --------------------------------------------------------------------------
def test_raw_api_mb_values_are_preserved():
    p = _plan(capacity_mb=30000, name="30 GB")
    assert p.capacity_mb == 30000                      # untouched
    assert p.data_gb == 30.0                           # the advertised number
    assert p.allowance_mb == Decimal(30720)            # the normalized allowance
    assert p.capacity_label() == "30 GB"               # the label as listed


def test_report_labels_do_not_misstate_provider_allowances():
    """Whatever the label prints, the engine must treat as at least that number of
    provider GB — a '30 GB' label can never gate as if it were 29.3 GB or 30,000 bytes."""
    for mb, name in [(30000, "30 GB"), (1500, "1.5 GB"), (500, "500 MB"),
                     (1000000, "1000 GB"), (24000, "24 GB")]:
        p = _plan(capacity_mb=mb, name=name)
        label = p.capacity_label()
        advertised = Decimal(label.split()[0])
        unit = label.split()[1]
        factor = {"GB": 1024, "MB": 1}[unit]
        assert p.allowance_mb == advertised * factor


def test_gb_label_renders_the_raw_number():
    assert _gb_label(3000) == "3 GB"
    assert _gb_label(1500) == "1.5 GB"
    assert _gb_label(500) == "500 MB"
    assert _gb_label(86) == "86 MB"


def test_unlimited_is_never_a_finite_allowance():
    p = _plan(capacity_mb=0)
    assert p.unlimited is True
    assert p.data_gb == 0.0
    assert p.allowance_mb == Decimal(0)
    # and the gate short-circuits to feasible for any need
    assert filters.meets_data_need_for_days(p, 1000.0, 30) is True


# --------------------------------------------------------------------------
# the two feasibility gates must never disagree
# --------------------------------------------------------------------------
def test_two_gates_agree_across_units_and_bases(tmp_path):
    engine = _engine(tmp_path)
    cases = [
        (30000, "30 GB"), (1500, "1.5 GB"), (1500, "1500 MB"), (500, "500 MB"),
        (30, "30 GB"), (1000, "1GB"), (614, "0.6 GB"), (30000, "BEST ASIA"),
        (1500, "China"), (999, "Asia"),
    ]
    for cap, name in cases:
        plan = _plan(capacity_mb=cap, name=name)
        for gb in ("0.5", "1", "1.5", "3", "10", "29", "29.999", "30", "31"):
            trip = build_trip([(ES, 1, 0)], daily_data_gb=gb, currency="USD")
            via_engine = engine._data_feasible(plan, [trip.legs[0]], float(gb))
            via_filters = filters.meets_data_need_for_days(plan, float(gb), 1)
            assert via_engine == via_filters, (
                f"gates disagree: capacity_mb={cap} name={name!r} need={gb} GB "
                f"(engine={via_engine}, filters={via_filters})"
            )


def test_a_plan_with_exactly_the_required_allowance_passes(tmp_path):
    """A plan advertised as exactly the need (1.5 GB) covers a 1.5 GB need."""
    engine = _engine(tmp_path)
    trip = build_trip([(ES, 1, 0)], daily_data_gb=1.5, currency="USD")
    assert trip.required_mb == Decimal(1536)
    assert engine._data_feasible(_plan(capacity_mb=1500, name="1.5 GB"),
                                 [trip.legs[0]], 1.5) is True


def test_a_plan_one_mb_below_the_requirement_fails(tmp_path):
    """1.499 GB = 1534.976 MB — under the 1536 MB need."""
    engine = _engine(tmp_path)
    trip = build_trip([(ES, 1, 0)], daily_data_gb=1.5, currency="USD")
    short = _plan(capacity_mb=1500, name="1.499 GB")
    assert short.allowance_mb == Decimal("1534.976")
    assert short.allowance_mb < trip.required_mb
    assert engine._data_feasible(short, [trip.legs[0]], 1.5) is False
    assert filters.meets_data_need_for_days(short, 1.5, 1) is False


def test_daily_refill_plan_answers_its_own_advertised_daily_cap(tmp_path):
    """A plan advertised as 1.5 GB/day delivers 1536 MB/day and meets a 1.5 GB/day need."""
    engine = _engine(tmp_path)
    trip = build_trip([(ES, 10, 0)], daily_data_gb=1.5, currency="USD")
    plan = _plan(capacity_mb=1500, name="1.5 GB/day", data_cap_per="day")
    assert plan.daily_cap_mb == Decimal(1536)
    assert engine._data_feasible(plan, [trip.legs[0]], 1.5) is True
    over = build_trip([(ES, 10, 0)], daily_data_gb=1.501, currency="USD")
    assert engine._data_feasible(plan, [over.legs[0]], 1.501) is False


# --------------------------------------------------------------------------
# price-per-GB uses the advertised GB
# --------------------------------------------------------------------------
def test_price_per_gb_uses_the_advertised_gb():
    p = _plan(capacity_mb=30000, name="30 GB", prices={"USD": 30.0})
    assert p.price_per_gb("USD") == pytest.approx(1.0)   # $30 per advertised GB
    p15 = _plan(capacity_mb=1500, name="1.5 GB", prices={"USD": 3.0})
    assert p15.price_per_gb("USD") == pytest.approx(2.0)  # $3 for 1.5 advertised GB


# --------------------------------------------------------------------------
# end to end: an exactly-big-enough plan must be buyable, a short one not,
# an unverified one surfaced
# --------------------------------------------------------------------------
def test_an_exact_fit_pool_plan_is_recommended(tmp_path):
    """30 GB needed at the provider convention is met by the 30 GB plan (30720 MB)."""
    trip = build_trip([(ES, 30, 0)], daily_data_gb=1.0, currency="USD")
    assert trip.required_mb == Decimal(30720)
    payload = build_plans_payload([_entry("pool-30", 30000, 30, 20.0, name="Spain 30GB/30D")])

    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        mock_plans_route(router, "spain", payload)
        engine = _engine(tmp_path)
        engine.load(trip)
        report = engine.recommend(trip)

    assert report.diagnostics["data_insufficient_filtered"] == 0
    assert report.recommended is not None
    assert len(report.recommended.plans) == 1
    assert report.recommended.meets_data is True


def test_a_pool_plan_that_is_genuinely_too_small_is_still_filtered(tmp_path):
    """30 GB needed (30720 MB); 29.999 GB = 30718.976 MB -> refused."""
    trip = build_trip([(ES, 30, 0)], daily_data_gb=1.0, currency="USD")
    payload = build_plans_payload(
        [_entry("pool-short", 29999, 30, 20.0, name="Spain 29.999GB")])

    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        mock_plans_route(router, "spain", payload)
        engine = _engine(tmp_path)
        engine.load(trip)
        report = engine.recommend(trip)

    assert report.diagnostics["data_insufficient_filtered"] == 1
    assert report.recommended is None


def test_reports_expose_the_unit_interpretation(tmp_path):
    """JSON carries the unit, its basis, confidence and note for every plan."""
    trip = build_trip([(ES, 30, 0)], daily_data_gb=1.0, currency="USD")
    payload = build_plans_payload([
        _entry("pool-30", 30000, 30, 20.0, name="Spain 30GB/30D"),
        _entry("pool-mb", 1500, 30, 2.0, name="Spain 1500 MB/30D"),
    ])

    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        mock_plans_route(router, "spain", payload)
        engine = _engine(tmp_path)
        engine.load(trip)
        report = engine.recommend(trip)

    d = report.recommended.plans[0].to_dict()
    assert d["capacity_mb"] == 30000
    assert d["capacity_unit"] == "GB"
    assert d["unit_basis"] == "explicit"
    assert d["unit_confidence"] == "high"
    assert "30GB" in d["unit_note"]
    assert d["allowance_mb"] == 30720


def test_concentrated_usage_rejects_total_sufficient_daily_insufficient(tmp_path):
    """End to end: on a concentrated-usage itinerary (2 GB/day), the cheap
    1 GB/day plan — whose 30-day total far exceeds the 10 GB need — must not be
    recommended; the 3 GB/day plan is, and the shortfall is counted, not hidden."""
    trip = build_trip([(ES, 5, 0)], daily_data_gb=2.0, currency="USD")
    payload = build_plans_payload([
        _entry("slow", 1000, 30, 5.0, name="Spain Daily 1GB", data_cap_per="day"),
        _entry("fast", 3000, 30, 9.0, name="Spain Daily 3GB", data_cap_per="day"),
    ])

    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        mock_plans_route(router, "spain", payload)
        engine = _engine(tmp_path)
        engine.load(trip)
        report = engine.recommend(trip)

    assert report.recommended is not None
    assert report.recommended.plans[0].plan.id == "fast"
    assert report.diagnostics["data_insufficient_filtered"] == 1

    # And when only the daily-insufficient plan exists, no strategy is claimed.
    payload_slow = build_plans_payload(
        [_entry("slow", 1000, 30, 5.0, name="Spain Daily 1GB", data_cap_per="day")])
    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        mock_plans_route(router, "spain", payload_slow)
        engine = _engine(tmp_path)
        engine.load(trip)
        report = engine.recommend(trip)

    assert report.recommended is None
    assert report.diagnostics["data_insufficient_filtered"] == 1


def test_an_unverified_plan_is_excluded_and_surfaced(tmp_path):
    """A 3500 with no unit evidence is neither guessed as 3.5 GB nor silently used."""
    trip = build_trip([(ES, 3, 0)], daily_data_gb=1.0, currency="USD")
    payload = build_plans_payload(
        [_entry("mystery", 3500, 30, 3.0, name="China")])

    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        mock_plans_route(router, "spain", payload)
        engine = _engine(tmp_path)
        engine.load(trip)
        report = engine.recommend(trip)

    assert report.recommended is None
    assert report.diagnostics["unverified_unit_excluded_total"] == 1
    e = report.diagnostics["unverified_unit_excluded"][0]
    assert e["name"] == "China"
    assert e["capacity_mb"] == 3500
    console = render_console(report, verbose=True)
    assert "data unit not resolvable from the listing" in console
    assert "China" in console
