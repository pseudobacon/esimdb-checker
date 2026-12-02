# HANDOFF — current state

A snapshot of **where the code stands and what is unresolved**. Design rationale lives in
[ARCHITECTURE.md](ARCHITECTURE.md); dated history lives in [DEVELOPMENT-LOG.md](DEVELOPMENT-LOG.md).

**There is no `PROGRESS.md`** — this repository has never had one. Dated development entries go in
`docs/DEVELOPMENT-LOG.md` (newest first). This file is replaced in place as state changes; it is not
a log, and session history does not belong here.

Snapshot date: **2026-12-03**. **`main` is at `cadd9db`** — the ambiguous-data-unit audit:
the four GoMoWorld 7-day plans were promoted through a documented, auditable provider-listing
evidence tier (new basis `researched`), and the remaining 29 ambiguous plans (GigSky cap-3500
daily variants, Tripuck pay-as-you-go) were determined genuinely unresolvable and stay
unverified. Before that: merge commit `bab4362` of
[PR #1](https://github.com/pseudobacon/esimdb-checker/pull/1) (merged, not squashed), which brought
in three commits: the performance/robustness pass (`712b96d`), the provider-convention data-unit
correction with title-derived unit resolution (`066ca6b`), and the per-day gate for daily-cap plan
feasibility (`5ee8a4f`). The source branch `perf-robustness-pass` was deliberately left intact at
`5ee8a4f` (local and remote). Working tree clean; nothing uncommitted.

## Status

- `uv run pytest -p no:cacheprovider` → **288 passed** (273 + 15 provider-research
  fixtures). `uv run ruff check .` → **clean**. Warm-cache
  `recommend` on a real four-leg itinerary is **~1.5 s**; a cold-cache run was re-verified
  2026-12-02 (recommendation unchanged: hybrid, 3 plans, £11.01; Simvito 1 GB/day/30d
  whole-trip £11.83).
- The suite takes **~95 s wall-clock while using ~5–7 s of CPU** under load. That is slow, **not
  hung**: the time belongs to `tests/test_wizard_tui.py`, whose Textual pilot waits in real time on
  `pilot.pause()` — ~3–4 s per test, ~90 s of the total. Allow 2–3 minutes before concluding a run
  has deadlocked.
- **Before believing a failure, clear `__pycache__`.** Editing a file so that its byte size is
  unchanged (e.g. `/1024.0` → `/1000.0`) can leave a stale `.pyc` that CPython accepts as fresh,
  because invalidation is `(mtime, size)` and second-granularity mtimes collide. The symptom is a
  test that fails while the source you are reading is correct — and it produces *different*
  failing subsets between runs, which reads exactly like cross-test flakiness. It has bitten this
  project twice in one session; the two failures reported at the start of 2026-12-02 (`test_cli.py`
  lead-days, `test_cli_wizard.py` output-path) were never reproduced and are the leading suspects,
  though that is not proven.
- **Recommendations move with live prices.** Not a refactor artefact: the same saved itinerary went
  from "hybrid, 3 plans, £12.36 cheapest" to "one Simvito 30 GB/30d, £12.56 cheapest" inside ten
  minutes, because the local plans re-priced on a cache re-fetch (hybrid £12.36 → £12.72). Report
  totals are point-in-time; the JSON publishes the snapshots, their SHA-256, fetch times and the FX
  rate, so re-derive with `--refresh` before acting on a number.

## What this is

A local, keyboard-driven CLI that reads esimdb.com's own JSON endpoints and recommends a
whole-itinerary eSIM purchase strategy (local / whole-trip / hybrid) against destinations, day
counts, data need, validity and budget. **Research only — it never buys or activates.** The TUI is
an itinerary interview, not a data-entry grid. No browser and no scraping: one country-page HTML GET
per destination (which embeds the product JSON) plus `/api/countries/list.json`.

## Commands

```
esimdb-checker recommend            # the recommender
esimdb-checker recommend-wizard     # TUI interview → itinerary file → recommendation
esimdb-checker plans|countries|resolve|fetch
```

`recommend` inputs: `--stop 'Country 5'` (repeatable; `+N` transfer days; `via Country` for a
layover; `''` for an uncharged transfer leg) or `--itinerary PATH`; plus `--days`, `--daily-data`,
`--transfer-data F`, `--currency`, `--budget` / `--budget-currency`, `--provider`,
`--include-capped`, `--strict-speed-cap`, `--activate-lead-days N` (default **1**),
`--max-purchases N`, `--fewer-sims [PCT]` (default 10), `--show-purchases N[,N…]|all`.
Output: `--json`, `--md`, `--out PATH`, `--verbose`, `--refresh`, `--save-itinerary PATH`,
`--overwrite`. Global: `--data-dir`.

## The output model

The default console/Markdown report **is the answer**: itinerary table, boxed ladder with a
what-it-buys column and `▸` on the recommended rung, named buy lists, recommendation. Diagnostics,
speed-cap status, provenance/snapshots and notes come from `--verbose`. `--json` is always complete
— the typed report carries the full audit trail, `to_text()` never repeats it, and the verification
assumptions block is no longer printed at all (it lives in JSON). `--show-purchases` expands other
ladder rows into install lists through the same `_buy_lines()` the recommendation uses: reporting,
never choosing.

## Invariants worth knowing

Each has a longer argument in [ARCHITECTURE.md §4](ARCHITECTURE.md) and dated evidence in
`DEVELOPMENT-LOG.md`. Breaking one is a regression, not a simplification.

1. **No scraping.** One HTML GET per destination (product JSON is embedded in a Vue variable,
   not in `<script type=application/json>` tags — those hold only the *page*'s state) plus
   `/api/countries/list.json`. `meta.description`/`meta.keywords` are a second source of ISO codes.
2. **Multi-country plans are real candidates**, not curiosities — they were the single largest
   missed saving on a real trip. The cheapest plan by unit rate is usually a **local** plan.
   Ranking them needs a two-level key `(unit_rate, price)`; currency and period are normalized.
3. **Day slots, not dates.** Each leg is `days` charged + `transfer_days` flying; a destination
   visited twice is two legs. Fractional day counts (`Taiwan 3.7`) were rejected — activation and
   validity are built on integers.
4. **Coverage comes from the site**, never invented. The only extra accepted is ISO-3166 naming
   (Taiwan→TW, Türkiye→TR); nothing that decides whether *China* is inside an "Asia" plan. So the
   recommendation can be wrong exactly where esimdb.com's own coverage list is wrong.
5. **A layover is a gate, not a day.** A leg's `via` country costs no days and no data but must
   appear on any plan serving that leg — including the local-plan shortcut, which must run the same
   check rather than trusting the leg's own page.
6. **Money is never mixed.** Prices are converted to the trip currency; the budget converts too
   (the budget's currency defaults to the trip's, so `--budget 50 --budget-currency USD` means
   "50 USD"). A ladder row's `vs_cheapest_pct` is null, not 0, when no floor exists.
7. **Speed caps are a local predicate**, `speed_filter_status.verified` is always `false`, and
   `mode` is always `local_predicate`. Upstream's toggle is a *client-side* filter (the payload is
   identical with and without it; the server ignores the parameter). "Capped" means an *unavoidable*
   throttle on the network — a country mentioning many operators is not capped.
8. **`--activate-lead-days` defaults to 1** (asserted by a test so it cannot drift; `0` reproduces
   the pre-2026-11 numbers). It shifts **validity only** — data need is a sum over served legs.
   The effect is counter-intuitive: a longer lead moves the optimum to *fewer* eSIMs. A negative
   activation day is valid output.
9. **A flying day has an owner.** `--transfer-data F` charges each transfer day F× the daily need:
   a leg's pre-days ride on that leg; a tail 0-day leg rides on the previous leg, which must then
   stay valid through the layover. F > 0 makes the engine reject plans not active on a charged
   pre-day or not valid through a charged tail day.
10. **Precedence is stated.** Cheapest stays the default; `--max-purchases` is a hard limit and
    `--fewer-sims` a tolerance measured against the *unrestricted* cheapest. A budget outranks
    convenience; a hard limit outranks a budget. Nothing that fits a limit → recommend nothing
    loudly, never quietly exceed it. Above 10 legs the contiguous-window fallback says "fewest
    purchases found" because it does not search every split.
11. **Every number in a report is reproducible**: snapshots, SHA-256, fetch times and the FX rate
    are in the JSON. `--refresh` is how you re-derive them; ECB rates are daily reference rates, not
    a card bill.
12. **Data units: provider convention (1 GB = 1024 MB), unit resolved by precedence, in exactly
    one place.** esimdb.com is a comparison site — it links to the providers who sell the plans,
    and providers quote GB allowances with 1 GB = 1024 MB. The API gives a raw number with **no
    explicit unit flag** and an inconsistent encoding ("30 GB" usually arrives as
    `capacity_mb` 30000 — base-1000 MB — but some listings store the bare figure, 30), so a
    magnitude-only rule ("1500 therefore 1.5 GB") is unsafe: it would misread a "1500 MB" package
    as 1536 MB. Resolution precedence in `src/esimdb_checker/units.py`
    (`units.interpret_capacity`): (1) an explicit source unit field if one ever exists; (2) the
    allowance stated in the plan title ("30 GB", "1.5GB", "500 MB", "1 GB/day"), authoritative for
    unit and value, with the raw `capacity_mb` preserved and cross-checked — a mismatch is flagged
    in `unit_note`, not resolved silently; (3) a documented provider-research lookup
    (`units.PROVIDER_RESEARCH`) when the title carries no quantity: an exact
    (provider, title, capacity, period) match to a plan whose provider's own public listing
    states the allowance verbatim — each entry records the source URL, the date fetched, and
    the listing line (current entries: GoMoWorld's four 7-day single-country plans, verified
    2026-12-03) — never on magnitude alone; (4) only when the title carries no quantity and no
    research entry matches: below 1000
    → MB, whole multiple of 1000 → GB, else **unverified** — kept raw, excluded from data
    feasibility, and surfaced in the report (`unverified_unit_excluded`), never guessed. Both
    feasibility gates (the engine's `_data_feasible` and `filters.meets_data_need_for_days`) read
    the same `Plan.allowance_mb`/`Plan.daily_cap_mb` and compare exact `Decimal` MB, so they
    cannot drift. Daily-cap plans are gated **per day, never in total**: the engine compares the
    refill cap against the trip's daily target (the worst day's requirement — charged days need
    exactly the daily rate, transfer days less), so `cap × period_days` can never substitute; the
    filter enforces the same rule via its `daily_data_gb` parameter (its total-only form is
    equivalent only when the need accrues uniformly across exactly the days given). JSON records per plan: raw value, unit, basis (`explicit`/`inferred`/
    `researched`/`unverified`), confidence, note. The history here matters: one gate used 1024 while labels and
    the other gate used 1000, a follow-up made *everything* 1000, and a later magnitude heuristic
    silently rescaled ambiguous values of 1000+ into GB — each was wrong in its own way. `tests/
    test_data_units.py` pins the precedence, the convention, and the two-gate agreement so none of
    it can return.

## Outstanding — manual / real-environment checks

Nothing in the suite covers these; they need a human and the live internet.

- **Cold-cache live fetch.** Tests mock HTTP; the 4-worker concurrent fetch (added 2026-11-30) has
  never run against esimdb.com for real. `rm -rf .cache && esimdb-checker recommend --itinerary …`
  and check progress still prints in itinerary order, nothing is rate-limited, and the wall time is
  sane.
- **The wizard by hand.** The TUI is covered by keyboard-driven tests only — nobody has *used* it.
  Navigation, edit-with-`e`, back/undo, and saving to a path with and without `--overwrite`.
- **Purchase-link verification.** Open the URLs a recommendation emits and confirm they are the
  plans named, at the prices shown, and that the validity terms on the site match what the report
  assumed. Upstream has no public API contract; this is the only end-to-end truth.
- **Provider activation semantics.** The API's `activationType` is absent for real plans
  (`activation_type` is `None`, and the assumptions say "activation terms: unspecified"), so the
  report can only *assume* the clock starts at installation. Whether a plan starts at purchase,
  download or first connection is a site/provider question, and it decides whether an exactly-fits
  validity window actually fits.

## Pending decisions (owner, not code)

- **Licence.** The repository is public with no licence, so default copyright applies and no reader
  has permission to reuse anything. `pyproject.toml` used to claim `MIT` with no LICENSE file; the
  false claim is gone. Choose a licence and add the field **and** the LICENSE file together — never
  the field alone.
- **The `live` extra and `live` pytest marker are aspirational.** `pyproject` declares playwright
  and registers the marker; **no test carries it and nothing imports playwright**. Either write the
  live smoke test or delete both.
- **No CI**, and no packaging/release flow. The suite is only as green as whoever last typed it.
  A runner would also catch the flakiness question above properly.
- **Duplicate-SKU purchase semantics.** A split may buy the same multi-country plan once per leg
  (`local_only` and the frontier's `k = legs` row both do it). Buying two copies is legal, so the
  search allows it, the assumptions say so, and the ladder row is marked `buys one plan twice`
  (`buys_same_plan_twice` in JSON). Whether the recommendation should *prefer* one copy — which
  needs SKU identity inside the partition DP, not just disclosure — is undecided and untested.

## Other debt

- `itinerary.py`'s currency list and the wizard's currency list are shared only by import; they
  should not be able to drift.
- No screenshots/GIF in the README.
- Not modelled at all: taxes, device bands, SIM locks, tethering/voice policy, registration.
  ESIM.DOG charges tax at checkout **only on Apple Pay**, so card purchases are shown at full
  accuracy; an Apple Pay total will exceed the report.

## Do not publish (ignored by design)

`itinerary.json` and any real trip file (`*.itinerary.json`, `itineraries/`, `trips/` — personal
travel plans), `.cache/` (acquired API snapshots), `report.md` / `report.json` / `*.report.*`
(generated), `.venv/`, all caches, `.env` (`!.env.example`), `*.pem`, `*.key`, browser profiles,
`*.log`, `*.out`, `scratch/`, `tmp/`. Synthetic test payloads live inline in `tests/` and *are*
published deliberately. `*.json` in general is **not** ignored, so fixtures stay trackable.
