"""Regression tests for the 2026-11-30 performance/robustness pass.

Each test pins one fixed bug or one optimisation whose observable behaviour must not
drift: engine reuse, HTTP retry policy, snapshot/FX cache damage, per-family parsing,
concurrent fetch ordering, memoised filters, and the contiguous-window frontier.
"""

from __future__ import annotations

import itertools
import json
import random

import httpx
import pytest
import respx
from conftest import (
    build_plan_entry,
    build_plans_payload,
    make_geo,
    make_provider,
    mock_geo_routes,
    mock_plans_route,
)

from esimdb_checker import catalog, config, filters, fx, http, snapshots
from esimdb_checker.coverage import resolve_coverage
from esimdb_checker.itinerary import build_trip
from esimdb_checker.models import Country
from esimdb_checker.recommend import RecommendationEngine

ES = Country(code="ES", name="Spain", slug="spain", region="europe")
FR = Country(code="FR", name="France", slug="france", region="europe")
IT = Country(code="IT", name="Italy", slug="italy", region="europe")
A = make_provider("A", "AlphaSim", "alphasim", 300)


def _entry(pid, name, cap_mb=5000, period=30, usd=5.0, **kw):
    return build_plan_entry(plan_id=pid, provider=A, name=name, capacity_mb=cap_mb,
                            period_days=period, prices={"USD": usd}, **kw)


@pytest.fixture
def no_sleep(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(http.time, "sleep", sleeps.append)
    return sleeps


# ---- engine reuse -----------------------------------------------------------
def test_reloaded_engine_forgets_the_previous_trip(tmp_path, no_sleep):
    first = build_trip([(ES, 3, 0)], daily_data_gb=1.0, currency="USD")
    second = build_trip([(FR, 3, 0)], daily_data_gb=1.0, currency="USD")
    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        router.get(config.plans_endpoint("spain")).respond(500)
        mock_plans_route(router, "france", build_plans_payload([_entry("fr", "France 5GB")]))
        client = httpx.Client(timeout=5)
        eng = RecommendationEngine(client, tmp_path, use_cache=False)
        eng.load(first)
        assert eng.recommend(first).diagnostics["fetch_failed_slugs"] == ["spain"]
        eng.load(second)
        report = eng.recommend(second)
        client.close()
    assert report.diagnostics["fetch_failed_slugs"] == []
    assert set(eng.plans_by_slug) == {"france"}
    assert report.totals["unique_plans_scanned"] == 1
    assert not any("spain" in u for u in report.source_urls)
    assert report.recommended is not None


def test_progress_is_reported_in_itinerary_order(tmp_path):
    trip = build_trip([(ES, 2, 0), (FR, 2, 0), (IT, 2, 0)], daily_data_gb=1.0,
                      currency="USD")
    calls = []
    with respx.mock(assert_all_called=False) as router:
        mock_geo_routes(router)
        for slug, name in (("spain", "Spain"), ("france", "France"), ("italy", "Italy")):
            mock_plans_route(router, slug, build_plans_payload([_entry(slug, f"{name} 5GB")]))
        client = httpx.Client(timeout=5)
        eng = RecommendationEngine(client, tmp_path, use_cache=False)
        eng.load(trip, progress=lambda *a: calls.append(a))
        client.close()
    assert calls == [(1, 3, "Spain"), (2, 3, "France"), (3, 3, "Italy")]
    assert list(eng.plans_by_slug) == ["spain", "france", "italy"]


# ---- HTTP retry policy -------------------------------------------------------
def test_non_retryable_status_fails_at_once(no_sleep):
    url = "https://example.test/missing"
    with respx.mock() as router:
        route = router.get(url).respond(404)
        with httpx.Client() as client, pytest.raises(http.FetchError, match="404"):
            http.http_get(client, url)
    assert route.call_count == 1
    assert no_sleep == []


def test_retryable_status_retries_without_a_trailing_sleep(no_sleep):
    url = "https://example.test/flaky"
    with respx.mock() as router:
        route = router.get(url).respond(503)
        with httpx.Client() as client, pytest.raises(http.FetchError):
            http.http_get(client, url)
    assert route.call_count == config.RETRIES
    assert len(no_sleep) == config.RETRIES - 1


def test_retry_recovers_after_a_transient_error(no_sleep):
    url = "https://example.test/recovers"
    with respx.mock() as router:
        router.get(url).mock(side_effect=[httpx.Response(503),
                                          httpx.ConnectError("boom"),
                                          httpx.Response(200, content=b"ok")])
        with httpx.Client() as client:
            assert http.http_get(client, url) == b"ok"
    assert len(no_sleep) == 2


# ---- snapshot cache damage ---------------------------------------------------
def test_missing_meta_file_still_yields_a_url(tmp_path):
    url = "https://example.test/data"
    snapshots.write_cache(tmp_path, url, b'{"x": 1}')
    _, meta_path = snapshots.snapshot_paths(tmp_path, url)
    meta_path.unlink()
    data, meta = http.fetch_json(httpx.Client(), url, tmp_path, use_cache=True)
    assert data == {"x": 1}
    assert meta["url"] == url and meta["source"] == "cache"


def test_corrupt_snapshot_is_refetched(tmp_path):
    url = "https://example.test/data"
    snapshots.write_cache(tmp_path, url, b'{"trunc')
    with respx.mock() as router:
        route = router.get(url).respond(200, json={"x": 2})
        with httpx.Client() as client:
            data, meta = http.fetch_json(client, url, tmp_path, use_cache=True)
    assert data == {"x": 2} and meta["source"] == "fetched"
    assert route.call_count == 1
    assert snapshots.load_cached_json(tmp_path, url)[0] == {"x": 2}


# ---- FX damage -----------------------------------------------------------------
def test_malformed_fx_response_degrades_to_unavailable(tmp_path):
    with respx.mock() as router:
        router.get(config.fx_endpoint("EUR")).respond(200, json={"rates": {}})
        with httpx.Client() as client:
            result = fx.fetch_fx(client, "EUR", tmp_path, use_cache=False)
    assert result.available is False and result.rate is None
    assert "unexpected FX response" in result.note


def test_malformed_fx_cache_is_ignored_and_refetched(tmp_path):
    (tmp_path / "fx_usd_EUR.json").write_text(
        json.dumps({"fetched_at": fx._now_iso(), "rate": None}), encoding="utf-8")
    with respx.mock() as router:
        router.get(config.fx_endpoint("EUR")).respond(
            200, json={"date": "2026-11-30", "rates": {"EUR": 0.9}})
        with httpx.Client() as client:
            result = fx.fetch_fx(client, "EUR", tmp_path, use_cache=True)
    assert result.available and result.rate == 0.9


# ---- parsing / coverage ------------------------------------------------------
def test_plans_sharing_a_family_do_not_share_mutable_fields():
    e = _entry("p1", "Spain 5GB")
    e["family"]["networks"] = ["Movistar"]
    payload = build_plans_payload([e])
    payload["plans"]["rows"].append([0, "p2", 3000, 7, {"USD": 3}, None, "Spain 3GB"])
    p1, p2 = catalog.parse_folded(payload, "spain")
    assert p1.provider == p2.provider == "AlphaSim"
    assert p1.networks == p2.networks == ["Movistar"]
    p1.networks.append("Orange")
    assert p2.networks == ["Movistar"]


def test_coverage_resolver_is_built_once_per_geo():
    geo = make_geo()
    assert resolve_coverage("Spain 5GB", geo).codes == ["ES"]
    first = geo._coverage_resolver
    assert resolve_coverage("Europe no Italy", geo).codes == ["ES", "FR"]
    assert geo._coverage_resolver is first


# ---- memoised filters --------------------------------------------------------
@pytest.mark.parametrize("strict, expected", [(False, {"clean", "after"}),
                                              (True, {"clean"})])
def test_cached_speed_verdict_matches_the_filter_rules(strict, expected, monkeypatch):
    plans = catalog.parse_folded(build_plans_payload([
        _entry("clean", "Spain 5GB"),
        _entry("after", "Spain 5GB", reduced_speed=128),
        _entry("hard", "Spain 5GB", speed_limit=5000),
        _entry("text", "Spain 5GB then 128kbps"),
    ]), "spain")
    eng = RecommendationEngine(httpx.Client(), None, strict_speed_cap=strict)
    calls = []
    real = filters.speed_cap_signals
    monkeypatch.setattr(filters, "speed_cap_signals", lambda p: calls.append(p.id) or real(p))
    for _ in range(3):
        assert {p.id for p in plans if eng._speed_ok(p)} == expected
    assert sorted(calls) == sorted(p.id for p in plans)  # once per plan, not per call
    for p in plans:  # the cached verdict is the one the uncached rule would give
        rule = (not filters.speed_cap_reasons(p)) if strict else not filters.always_throttled(p)
        assert eng._speed_ok(p) == rule


# ---- contiguous-window frontier --------------------------------------------------
def _brute_window_frontier(base, n):
    def cost(window):
        return min((c for m, (c, _) in base.items() if m & window == window),
                   default=float("inf"))
    out = {}
    for k in range(1, n + 1):
        best = float("inf")
        for cuts in itertools.combinations(range(1, n), k - 1):
            bounds = (0, *cuts, n)
            total = sum(cost(sum(1 << i for i in range(a, b)))
                        for a, b in itertools.pairwise(bounds))
            best = min(best, total)
        if best < float("inf"):
            out[k] = round(best, 6)
    return out


def test_window_frontier_matches_brute_force():
    rng = random.Random(1130)
    for _ in range(150):
        n = rng.randint(1, 9)
        base = {}
        for _ in range(rng.randint(1, 25)):
            a = rng.randrange(n)
            b = rng.randrange(a, n)
            base[sum(1 << i for i in range(a, b + 1))] = (round(rng.uniform(1, 50), 2), "p")
        for i in range(n):
            if rng.random() < 0.8:
                base.setdefault(1 << i, (round(rng.uniform(1, 20), 2), "l"))
        eng = RecommendationEngine.__new__(RecommendationEngine)
        eng.legs = [(i, None) for i in range(n)]
        bit = {i: i for i in range(n)}
        got = eng._window_frontier(base, bit, bit)
        prices = {}
        for k, groups in got.items():
            # groups are contiguous, ordered, disjoint and cover every leg
            assert sum(m for m, _ in groups) == (1 << n) - 1
            assert len(groups) == k
            prices[k] = round(sum(min(c for m, (c, _) in base.items() if m & g == g)
                                  for g, _ in groups), 6)
        assert prices == _brute_window_frontier(base, n)
