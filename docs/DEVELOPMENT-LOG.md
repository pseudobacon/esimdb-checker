# Development log

Dated, newest first. Compact design rationale is in [ARCHITECTURE.md](ARCHITECTURE.md);
the current-state snapshot is in [HANDOFF.md](HANDOFF.md).

---

## 2026-12-03 — Audit: ambiguous data-unit plans; provider-listing evidence promotes four

Question: for the 33 plans the live diagnostics surfaced as `unverified`, can the title,
the provider page, or another public field establish the data unit and allowance — and may
any of them be promoted from unverified to confirmed? Rule applied: promote only on
**explicit, plan-specific evidence; never on magnitude alone**.

**Inventory (2026-12-02 live cache, `asia-2026-remaining`).** 33 unverified plan IDs = 15
unique listings in three patterns:

1. **GigSky** — cap 3500, bare destination titles ("Asia Pacific", "China", …), no notes,
   1-day pool plus 3/7/15-day daily-refill variants (same cap, distinct plan IDs).
2. **GoMoWorld** — caps 1200/1700/2500, period 7, bare destination titles, boilerplate
   activation note only.
3. **Tripuck eSIM** — "<Dest> Pay-as-you-go", odd caps 3070–5450, period 0, $5.

**Evidence check, per pattern.**

- Folded API (the tool's only data source): no title states a unit (by definition), the
  `notes` fields are empty or activation boilerplate, no structured unit field exists, and
  no sibling plan anywhere on the five fetched pages shares one of the raw caps with an
  explicit unit in its title (GigSky and GoMoWorld systematically use bare destination
  names; Tripuck's 3,729 titled plans use clean base-1000 figures, none matching the
  pay-as-you-go caps). In-page evidence: **none**.
- **GigSky provider page** (gigsky.com, checked 2026-12-03): a client-rendered app; the
  static HTML carries only i18n template strings for *unlimited*-plan throttling
  ("Unlimited plans will slow after 2.5/3.5/5 GB per day…") — fair-use thresholds, not an
  allowance statement for these capped plans. Plan data loads at runtime from an
  undocumented third-party endpoint. **No explicit evidence; stays unverified.**
- **Tripuck** (tripuck.com): behind a Cloudflare challenge for non-JS clients. **No
  evidence obtainable; stays unverified.**
- **GoMoWorld provider pages** (gomoworld.com destination pages, statically rendered):
  each page lists the 7-day plan verbatim — China "1.2GB  7-day plan  €3.99", Indonesia
  "1.7GB  7-day plan  €3.99", Taiwan "1.7GB  7-day plan  €3.99", Thailand "2.5GB  7-day
  plan  €3.99". Each matches its API row on provider, title, raw cap (1200/1700/1700/2500),
  period (7) and EUR price (3.99). **Explicit, plan-specific, corroborated — promoted.**

**Implementation (commit `cadd9db`).** A documented provider-research tier in
`units.py`: `PROVIDER_RESEARCH`, a frozen table of `ProviderResearch` entries keyed by
exact `(provider_slug, title, capacity_mb, period_days)`; `interpret_capacity` gains
optional `provider_slug`/`period_days` (called from `Plan.__post_init__`, which already
holds both). A match returns a new basis **`researched`** with the source URL, fetch date
and verbatim quote in `unit_note`; no match falls through to the existing fallback /
unverified tiers unchanged. No recommendation-engine logic was touched — the audit found
no engine defect; the engine already excludes unverified plans correctly. `models.py`
`unit_basis` docs updated. Deliberately not done: scraping provider pages in the
pipeline (out of scope for a read-only folded-API client; the evidence is static, cited,
and re-checkable by hand — drop an entry if a listing changes).

**Tests.** `tests/test_provider_research.py` (15 tests, fully offline): the four GoMoWorld
promotions at unit level; negative cases proving the tier never fires without an exact
match (missing/different provider slug, wrong period, wrong title/cap, period 0);
evidence-auditability checks on the table; an end-to-end fixture shaped like the observed
rows (GoMoWorld + GigSky + Tripuck patterns, boilerplate note, daily-refill variants,
pay-as-you-go) asserting the researched plan is recommended and the other two patterns
stay in `unverified_unit_excluded`. `build_plan_entry` in conftest gained a
`pay_as_you_go` flag. Suite: **288 passed**, ruff clean.

**Live verification (warm cache, 2026-12-03).** `unverified_unit_excluded_total` 33 →
**29**; all four GoMoWorld 7-day plans resolve `basis=researched`, GB, values
1.2/1.7/1.7/2.5, `allowance_mb` 1228.8/1740.8/1740.8/2560.0 (1024 rescale); the other
GoMoWorld listings (clean multiples of 1000) are untouched by the tier (still
`inferred`). The 29 remaining — 24 GigSky cap-3500 variants + 5 Tripuck pay-as-you-go —
are **genuinely unresolvable** from any explicit public source reachable without
client-side rendering or bypassing a bot challenge.

---

## 2026-12-02 — Merge: PR #1 into main (merge commit, history preserved)

[PR #1](https://github.com/pseudobacon/esimdb-checker/pull/1) ("Performance, robustness, and
provider data-unit handling") was merged into `main` with `git merge --no-ff` — **no squash, no
force-push, source branch not deleted**. The three constituent commits, in order:

1. `712b96d` — Performance and robustness pass: memoized plan filters, faster search paths, safer
   HTTP fetch handling, snapshot provenance, `tests/test_robustness.py`.
2. `066ca6b` — Data units: provider convention (1 GB = 1024 MB) applied through one module, unit
   resolution by precedence (explicit source field → title-stated allowance → conservative
   documented fallback), ambiguous values kept raw, marked `unverified`, excluded from both
   feasibility gates and surfaced in the report/JSON with per-plan provenance.
3. `5ee8a4f` — Per-day feasibility: audit confirmed the engine already gates daily-cap plans per
   day (cap vs the trip's daily target, the worst day's requirement); `meets_data_need_for_days`
   gained the optional `daily_data_gb` parameter so the filter cannot diverge from the engine on a
   concentrated-usage itinerary; three new deterministic tests.

**Merge verification.** Pre-merge: PR open and mergeable, base `main` / head
`perf-robustness-pass`, head OID `5ee8a4f7379a2b0bd5e407a15b21a67fa32d21f4`, working tree clean,
local branch identical to its upstream. Post-merge: merge commit
`bab436242c234728206483139746427e12514fdc` on `main` (local and remote SHAs match after a plain
`git push origin main`); GitHub marks the PR MERGED with that same merge commit; all three source
commits reachable from `main`; `perf-robustness-pass` left intact at `5ee8a4f` on both local and
remote; working tree clean. Test/lint state at the merge point: 273 passed, ruff clean.

---

## 2026-12-02 — Audit: daily-refill feasibility is (and now provably stays) per-day

Question: does the recommendation engine separately verify that a daily-cap plan's refill cap
satisfies each itinerary day's individual requirement, or only an aggregate
(`daily_cap_mb × active_days ≥ required_mb`, as `filters.meets_data_need_for_days` computes)?

**Finding: yes, the engine already verifies per day — the aggregate never runs in it.**
`_data_feasible` (recommend.py) takes the daily-refill branch *before* any total is computed:
`cap >= units.required_mb(daily_target)`, where `daily_target` is the trip's per-day rate. The
model's per-day requirement is uniform — every charged day needs exactly `daily_data_gb`,
transfer days need `transfer_data × daily_data_gb` (less) — so that single comparison is a proof
the cap meets *each* day, worst day included. Every recommendation path (local pick, whole-trip,
hybrid, `_servable_scopes`) funnels through `_serves` → `_data_feasible`, and nowhere in the
engine is `cap × period_days` formed for a refill plan: a refill plan's total is unbounded over
its validity, the refill rate is the only binding constraint. The aggregate form exists only in
`filters.meets_data_need_for_days`, which the engine does not call (it is the diagnostics/public
helper).

**The divergence hole.** The two "must never disagree" gates agree whenever the need accrues
uniformly across exactly the days given (then `cap × days ≥ need` is algebraically
`cap ≥ need/days`). They can disagree when a caller passes `days` that exceed the accrual window
— e.g. the plan's 30-day period against a 5-day concentrated need of 10 GB: a 1 GB/day plan
passes `meets_data_need_for_days(p, 10.0, 30)` (30720 ≥ 10240) although it cannot deliver 2 GB
on any day. That is exactly the failure mode the gate exists to prevent, so the hole is closed:
`meets_data_need_for_days` now takes an optional `daily_data_gb`; for daily-cap plans the
per-day cap must cover it (aggregate check preserved), and without it the function keeps its
previous average semantics, so no existing caller changes behavior. The engine's gate and the
filter's docstrings now state the relationship explicitly (per-day is authoritative; the total
is equivalent only under uniform accrual).

**Tests (deterministic, offline).** `test_daily_cap_is_gated_per_day_not_in_total` (engine:
5 days @ 2.0 GB/day; a 1 GB/day plan with 30 GB total is rejected, a 3 GB/day plan accepted,
and both gates agree); `test_meets_data_need_enforces_the_daily_requirement_when_given`
(filter: total-sufficient/daily-insufficient plan fails with `daily_data_gb=2.0`, passes with
`1.0`, pool plans unaffected); `test_concentrated_usage_rejects_total_sufficient_daily_insufficient`
(full `recommend`: the cheap daily-insufficient plan is filtered and counted, the 3 GB/day plan
is recommended; with only the insufficient plan, no strategy is claimed). Suite 270 → **273
passed**, ruff clean. Docs: ARCHITECTURE feasibility rule, HANDOFF invariant 12 extended.

---

## 2026-12-02 — Unit resolution: the magnitude heuristic is unsafe; resolve the unit, not the size

The provider convention from the entry below (1 GB = 1024 MB) is **unchanged and correct for
feasibility**. What changed is *how the unit is determined*. The previous code had a single
implicit rule: `capacity_mb >= 1000` → advertised GB (rescale ×1024), else MB. That is unsafe:
a provider listing that says **"1500 MB"** arrives with `capacity_mb = 1500` and was silently
rescaled to 1.5 GB (1536 MB), overstating its allowance by 36 MB. Worse, the API's own encoding
is inconsistent — the folded payload has **no explicit unit field** (the row is
`[familyIdx, planId, capacityMB, periodDays, prices, null, name, dataCapPer?, notes?]`), and
`capacityMB` is usually the advertised figure in base-1000 MB ("30 GB" → 30000) but some
listings store the bare figure ("30 GB" → 30). So the number alone never determined the unit;
only the listing's text did.

**What the data says.** Across all 29,914 rows of the live folded payload: 87% of finite plans
state their allowance in the title ("30GB/30Days", "1.5 GB", "500 MB", "1 GB/day"), of which the
stated value cross-checks against `capacity_mb` in ~99.5% of cases (×1000 encoding, ×1, or the
rare binary "0.6 GB" → 614). Only ~10 plans in the entire catalog are genuinely ambiguous:
finite, no title quantity, and neither below 1000 nor a whole multiple of 1000 (e.g. a bare
`3500`).

**The precedence now implemented in `units.interpret_capacity`** (computed once per plan in
`Plan.__post_init__`):

1. **Explicit source unit** — a structured unit field, if a future payload exposes one (it
today does not; the hook is documented).
2. **Title-derived unit** — parse the plan name for data quantities; speed tokens are rejected
(`kbps`, `MB/s`, `5G`); per-day figures are detected ("1GB/day", "Daily 500MB") and are not
confused with pool+period ("30GB/30Days" is not per-day). When the title states a quantity it is
authoritative for unit *and* advertised value; the raw `capacity_mb` is preserved verbatim and
cross-checked — a mismatch (e.g. "1.02GB" with raw 1000) is flagged in the note with medium
confidence, never silently resolved. Daily-refill plans take the per-day figure when the title
states one, otherwise the unit from the title and the per-day magnitude from the API's encoding.
3. **Conservative fallback** — only when the title carries no quantity: below 1000 → MB (no
provider advertises sub-GB in GB); whole multiple of 1000 → GB; anything else → **unverified**:
the raw value is retained, `allowance_mb` is `None`, both feasibility gates exclude the plan, and
the report surfaces it (`unverified_unit_excluded` in JSON and a verbose-diagnostics line with the
raw value and reason) instead of guessing.

**Why threshold-only classification is insufficient.** A threshold encodes a guess about how a
number was produced, but the same number is produced two different ways ("1500 MB" and "1.5 GB"
both store 1500; "30 GB" stores 30000 *or* 30). No threshold on the number alone can tell those
apart; only the listing's own text can. Where the text is silent, the honest answer is "unknown
unit", not a rescaled guess — and the difference matters directionally: rescaling 1500 to 1536
makes a plan look 36 MB bigger than it may be, which is exactly the failure mode the data gate
exists to prevent.

**Changed.** `units.py` rewritten around `CapacityInterpretation` (raw value, unit, unit text,
value, basis, confidence, normalized MB, note); `provider_allowance_mb` (the magnitude function)
removed so the unsafe rule cannot be reused. `Plan` gains `capacity_interpretation` /
`capacity_unit` / `unit_basis` / `unit_confidence` / `unit_note` / `unverified_unit`, and
`allowance_mb`/`daily_cap_mb` can now be `None` (unverified). Both gates read the same
interpretation. `StrategyPlan.to_dict` and the regional-alternatives JSON carry the raw value,
unit, basis, confidence and note; `render_console(verbose)` lists unverified plans. `tests/
test_data_units.py` rewritten: 19 new/changed tests covering the required cases ("1500 MB" stays
1500; "1.5 GB" → 1536; "30 GB" → 30720 whether raw is 30 or 30000; ambiguous 1500 not rescaled;
title beats magnitude; common formats parse; malformed text flagged; both gates agree; reports
expose the interpretation). Suite: 251 → **270 passed**, ruff clean.

**Live re-verification (cold cache).** `rm -rf .cache && esimdb-checker recommend --itinerary
asia-2026-remaining.itinerary.json`: recommendation **unchanged** — hybrid, 3 plans, £11.01
(ESIM.DOG Asia 20 GB + ASIMGO China 1 GB/day + ESIM.DOG Taiwan 3 GB); Simvito 1 GB/day/30d
whole-trip still £11.83 and interprets as 1024 MB/day (30720 MB over the 30-day trip). All three
recommended plans now carry `explicit`/`high` unit provenance with the same MB values as before
(20480 / 1024 / 3072). 33 ambiguous plans across the five destination pages are surfaced in the
verbose diagnostics and JSON (e.g. "Indonesia" raw 3500, GigSky) — under the old heuristic they
were silently rescaled 3.5 GB and could have been recommended.

---

## 2026-12-02 — Correction: the base-1000 unit change was wrong

The entry below (same day) concluded that data units should be base-1000 and changed
`Plan.data_gb`, `Plan.daily_cap_gb` and the feasibility gates to divide by 1000. **That was
incorrect and is now corrected.** This entry supersedes its unit conclusion; the 28 GB
arithmetic it documented is still correct.

**Why base-1000 was wrong.** esimdb.com does not sell eSIMs — it is a comparison site that links
to the providers who do. The providers quote their GB allowances using the provider convention,
**1 GB = 1024 MB**. The API's `capacity_mb` is simply the *advertised number* encoded in
base-1000 MB (the site's display unit): a plan advertised as "30 GB" arrives as 30000. Treating
30000 as a byte count (as the base-1000 change did) understates what the provider actually
delivers. The correct normalization: a "30 GB" plan is **30720 MB**; a "1.5 GB" plan is **1536
MB**; a 1.5 GB/day requirement is **1536 MB/day**. (The observation that 84k+ plan names match
MB/1000 is a fact about the API's *encoding*, not about the providers' selling convention.)

**What changed.**

- New module `src/esimdb_checker/units.py` is the single source of the policy:
  `PROVIDER_GB_TO_MB = 1024`, `advertised_gb` (the listing's own number),
  `provider_allowance_mb` (advertised GB × 1024; advertised MB kept as-is), `required_mb`
  (user need × 1024), all exact `Decimal`. It states that the convention is an assumption about
  provider-advertised units, not a guarantee of carrier billing or real-world usable data.
- `Plan.data_gb` / `daily_cap_gb` are now the *advertised* number (display and `price_per_gb`
  only); new `Plan.allowance_mb` / `daily_cap_mb` carry the normalized provider MB used for
  feasibility. `Leg.required_mb` / `Trip.required_mb` carry the exact requirement; `Trip.to_dict`
  and each purchased `StrategyPlan` now publish `capacity_mb` (raw), `advertised_gb` and
  `allowance_mb` for provenance.
- Both feasibility gates — the engine's `_data_feasible` and
  `filters.meets_data_need_for_days` — compare normalized allowance against required MB with exact
  `Decimal` arithmetic (no float equality, no `1e-9` tolerance, no rounding). The earlier
  inconsistency (one gate 1024, the other 1000) is eliminated, and the base-1000 follow-up is
  reverted. The raw `capacity_mb` is never modified; "unlimited" (`capacity_mb == 0`) is never
  reinterpreted as a finite 0 MB pool.
- `tests/test_data_units.py` rewritten for the provider convention: 1 GB = 1024 MB, 1.5 GB =
  1536 MB, 30 GB = 30720 MB, a 1.5 GB/day need = 1536 MB/day, an exactly-fitting plan passes,
  a plan one MB below the requirement fails (1499 raw MB → 1534.976 MB < 1536), raw values
  preserved, repeated conversion does not drift, the two gates agree across a spread of
  capacities/requirements, price-per-GB is consistent, and labels do not misstate the allowance.
  The one retuned fixture (`test_recommend.py`) now documents that advertised 4 GB = 4096 MB.
- README and ARCHITECTURE corrected: esimdb.com is stated to be a comparison/linking site whose
  providers sell the plans; the provider convention (1024) is documented as the feasibility
  assumption; the "1 GB = 1000 MB" and "slightly conservative" claims are removed; where raw API
  units are preserved and where normalization occurs is documented.

**Verification.** Full offline suite: **251 passed**, ruff clean. Live cold-cache run of
`asia-2026-remaining.itinerary.json` (requirement 28.0 GB = 28672 MB): the Simvito 30 GB plan is
evaluated at 30720 MB, still feasible (headroom 2048 MB), and the recommendation is unchanged;
the 128 kbps post-allowance throttle warning and the activation/validity assumptions remain
accurate. See the live check recorded at the end of this entry's session.

---

## 2026-12-02 — Required data explained, and the unit bug it exposed

Started as "why does the report say 28 GB for a 26-day trip at 1.5 GB/day?" The arithmetic was
fine. Following the number to its source found a real defect in a different place.

**The 28 GB was right; the premise was not.** The requirement is per leg, exact, `Decimal`:
`(days + transfer_days × transfer_data) × daily_data_gb`. That itinerary's saved file sets
`daily_data_gb: 1.0` and `transfer_data: 0.5`, so 26 charged days + four flying days at a half
each = 28.0 GB, and every leg's figure matches the formula. Two things were wrong in the question:
the trip's daily target is 1.0, not the 1.5 CLI default — `--daily-data`/`--transfer-data` default
to *unset* so a saved file cannot be silently re-priced by an unquoted default — and even at 1.5
the answer is **42 GB** (26×1.5 + 4×0.75), not 39, because flying days carry data. `via` contributes
nothing on either axis; it is a coverage gate. Verified by re-running the same file with
`--daily-data 1.5` and reading 42.0 back out. Documented in README ("How the required data is
calculated", with the table-column meanings: a leg's flying day sits *before* its displayed travel-
day span) and in ARCHITECTURE §4 (new "Required data" subsection, plus the file-wins precedence).

**The defect: the engine gated capacity in binary GB while everything else used the site's.**
`models._gb_label` prints base-1000 (justified in-code: 84k+ plan names match MB/1000, zero match
MB/1024) and `filters.meets_data_need_for_days` converts with `need_mb = data_gb * 1000` — but
`Plan.data_gb` and `Plan.daily_cap_gb` returned `capacity_mb / 1024.0`, and
`RecommendationEngine._data_feasible` compares that against a need written in the site's GB. So
for one 10,000 MB plan and one 10.0 GB need, filters answered *feasible* and the engine answered
*infeasible* — the same question, two units, in the same report. Every pool allowance was
understated by 7.4%: a plan sold as "30 GB" was gated as 29.30 GB, and a plan sold as **"1.5 GB/day"
felt a 1.5 GB/day need by 2.5% and was refused.** Both the code comment and ARCHITECTURE §1 asserted
this was deliberate and "slightly conservative"; it was neither — the comment claimed feasibility
used "the raw MB", which is not what the code did.

Fixed to base-1000 across the properties, so label, engine gate and diagnostics gate agree. Scope
of the change is bounded and worth stating: `unit_rate` is `price / data_gb`, a uniform 1.074×
factor on every plan, so **unit-rate ranking is untouched** — only threshold comparisons move, and
they move toward the truth, i.e. plans previously rejected for a phantom shortfall become eligible
again. This trip's answer did not move (28.0 needed clears both 29.30 and 30.0).

**Tests.** `tests/test_data_units.py` — 9 tests: the divisor itself, unlimited, the two-gates-agree
invariant, an exactly-fits pool plan recommended end-to-end, a "1.5 GB/day" refill plan answering a
1.5 GB/day need, and a label/gate drift guard that walks the capacities a report can print and
asserts the engine accepts exactly what the label claims. Six of the nine fail on the old code
(verified by restoring the 1024 divisor) and all nine pass after the fix. Two guards pass either way
on purpose: 9,999 MB is still refused for 10 GB, and 29,999 MB still ends with no recommendation —
fixing a too-strict gate must not make it a rubber stamp. One existing fixture had encoded the bug
as a premise (`capacity_mb=4500` commented "4.39 GB: short by a hair") and was retuned to 4,000 MB
with a comment saying why; the test's actual point — the flying day comes out of the serving plan's
allowance — is unchanged. Suite **233 → 242 passed**, ruff clean.

**A stale `.pyc` produced fake failures here, twice.** An edit that preserves byte size
(`/1024.0` → `/1000.0`) plus second-granularity mtimes let CPython accept the cached bytecode, so
the suite failed against source that was already correct, with a *different* failing subset each
run — indistinguishable from cross-test flakiness. `inspect.getsource` said `/1000.0` while the
function returned `/1024` values, which is the tell. Cleared `__pycache__`; recorded in HANDOFF as
the first thing to try before believing a failure, and the likely (unproven) cause of the two
failures earlier on 2026-12-02.

**The rest of the verification, on live data.** The Simvito 30 GB/30d plan holds 30,000 MB against
28.0 GB needed — 2,000 MB spare, ~7%. The post-allowance throttle is surfaced correctly:
`speed_limit=None`, `reduced_speed=128`, so it is classified as after-allowance (not excluded by
default) and printed inline on the buy line as `⚠ then 128 kbps after the allowance`, with the
JSON assumption stating why it is acceptable. Validity is the sharp edge: activation day 1 (first
arrival day 2, lead 1), 30-day window = days 1–30, trip ends day 30 — **zero days of slack**, and
`activationType` is absent upstream ("activation terms: unspecified"), so a clock that starts at
download rather than installation strands the last day. The plan is listed on 5 country pages — all
four legs *and* Vietnam, so the layover gate is satisfied by the plan actually recommended.
Savings arithmetic checks out: £13.85 − £12.56 = £1.29, £12.72 − £12.56 = £0.16, and the ladder's
+9.0%/+1.3%/+10.2% against the £12.56 floor.

What moved was the market: within ten minutes the same file went from "hybrid 3 plans, £12.36
cheapest" to "Simvito 30 GB/30d, £12.56 cheapest" as the local plans re-priced on a cache re-fetch.
That is the honest behaviour of a tool reading live prices, and HANDOFF now says so plainly instead
of implying recommendations are stable.

## 2026-12-02 — Verification of the performance pass; docs consolidated

No engine changes. This entry records what a real trip was used to check, the test status, and a
doc tidy-up.

**The 2026-11-30 refactor does not move the answer.** Re-running a live saved itinerary (four legs,
Vietnam as a `via` gate) after the refactor returns the same strategies, the same three purchases,
and the same recommendation ordering as before it: cheapest a 3-plan hybrid, `fewest_that_works` a
single 30 GB/30-day regional. Runtime on a warm cache is **~1.5 s**, consistent with the 2.2 s →
1.2 s claimed in that entry.

**Live FX is the only thing that moved.** Prices are converted through a live ECB rate, so the same
trip repriced itself between the two runs a few days apart: whole-trip **£12.52 → £12.56**,
cheapest hybrid **£12.34 → £12.36**, the two ESIM.DOG locals £2.09 → £2.10 and £3.26 → £3.27, the
2- and 4-eSIM rungs £13.64 → £13.68 and £13.46 → £13.48. The Tripuck regional was unchanged at
£6.99. Every ranking, every `vs cheapest` ordering and both savings claims survived; the hybrid's
edge over the whole-trip option widened £0.18 → £0.20. A pence-level FX drift that reorders nothing
is the expected behaviour, and it is why the report publishes the rate and its timestamp rather than
a bare total.

**Tests: 233 passed, `ruff check .` clean, on five consecutive runs.** The first run of the session
was misleading twice over and is worth recording so nobody re-litigates it: it reported two failures
(`test_activate_lead_days_reaches_the_engine`, `test_wizard_output_path_failure_is_a_clean_error`)
that passed individually and then never reappeared, and a targeted re-run exceeded a 120 s timeout.
That run was **slow, not hung** — the full suite is ~95 s wall-clock on ~7 s of CPU under load
because the Textual pilot in `tests/test_wizard_tui.py` waits in real time on `pilot.pause()`. No
mechanism for the two failures was found and none is claimed; they are unproven. The engine's new
per-plan memoization is the obvious first suspect if they ever return deterministically.

**Docs**: `docs/HANDOFF.md` rewritten as a current-state snapshot only (it had accumulated session
history, and its completed-work sections duplicated the log). It now states plainly that there is no
`PROGRESS.md` in this repository — there never was — and that dated entries belong here. Outstanding
manual checks and the open decisions (licence, `live` marker, CI, duplicate-SKU semantics) are
carried in the handoff, not here.

*Erratum, later the same day.* The "same three purchases" and "live FX is the only thing that
moved" observations above are point-in-time and now superseded: the recommendation for that
itinerary flipped to a single 30 GB plan within ten minutes, and the cause was the local plans
re-pricing on a cache re-fetch, not FX alone. See the entry above — and note that the claim
"recommendations are unchanged" is only ever true of a refactor diffed against a snapshot, never of
the tool's output across days.

---

## 2026-11-30 — Performance and robustness pass

A profile of the six-leg Asia itinerary showed most of the time going to work repeated per
plan: the speed-cap regexes ran ~1.1M times and the subset-feasibility search made ~254k
`_serves` calls. Recommendations are unchanged on the saved itineraries (JSON identical apart
from timestamps); end-to-end time dropped from ~2.2s to ~1.2s.

- **Per-plan memoization** in the engine: speed-cap signals and purchasability are computed
  once per plan id (`_signals`, `_purchasable`).
- **`_servable_scopes` is cached by plan shape** (covered legs, capacity, refill, period),
  the only plan fields `_serves` reads, so identical bundles from different providers share
  one answer. The "windowed plans" disclosure count is still per plan.
- **`parse_folded`** parses each family/provider once instead of once per row.
- **Contiguous-window frontier** (>10 legs) is now an O(n³) prefix DP, replacing the O(n⁵)
  interval DP. Costs per purchase count matched the old version on 300 random trips, but
  when two splits cost the same it may pick a different one. The exact partition DP walks
  masks in numeric order (no sort) and bounds `k` by the subset size.
- **Destination catalogs are fetched concurrently** (4 workers). Progress is still reported
  in itinerary order, naming the destination being waited on.
- **Bug fixes:** `load()` now clears the previous trip's catalogs, fetch status, manifests and
  source URLs, so a reused engine cannot report a stale failure. HTTP no longer retries
  non-retryable 4xx errors or sleeps after the last attempt. A missing `.meta.json` no longer
  crashes the report (`KeyError: 'url'`), and a corrupt snapshot is refetched. Malformed FX
  responses or cache files now fall back to "FX unavailable" instead of raising. Cached
  snapshots are read once, not twice. `resolve_coverage` reuses one compiled resolver per `Geo`.
- **Tests:** `tests/test_robustness.py` (14 tests). Each bug fix has a test that fails on
  the pre-change code (verified by running it against the old `src/`). The speed-filter
  cache is checked against the uncached rule, and the window frontier against a
  brute-force enumeration of contiguous splits.

---

## 2026-11-22 — The report had grown an audit trail; the answer went under it

The default console output carried everything: diagnostics, the speed-cap status block,
provenance/notes, snapshot hashes, a family table beside the ladder, per-strategy
verification assumptions, and a "Budget: none specified." line. The answer — the ladder and
the recommendation — was a minority of what was printed. The ask: the default output is the
answer; the audit trail is opt-in; the ladder becomes the boxed table; and the TUI shows the
results in place instead of dropping back to the shell.

- **`--verbose`** (shared output arg, both commands): console and Markdown skip diagnostics,
  speed-cap status, provenance/notes/snapshots, and the no-budget line by default; the flag
  restores them. JSON is deliberately untouched — it is the machine record, and pruning it
  would change the schema.
- **Verification assumptions are no longer printed** in console/Markdown (recommendation and
  `--show-purchases` rows alike). They remain in the JSON, and the speed-cap warning still sits
  on the plan's price line via `_plan_bits`, so a capped plan is never silently cleaner than it
  is. The now-unused `_strategy_detail_lines` helper was deleted.
- **The family table is gone** — redundant: every ladder rung says what it buys, and the new
  table carries a "What it buys" column (`_buys_summary`: one plan → provider + capacity/validity;
  a few → their names; local-only → "locals for all N stays"). The recommended rung is marked
  `▸` with a legend, because with `--fewer-sims`/`--max-purchases` the recommended rung is not
  always the cheapest one.
- **The ladder renders as a boxed table** (`_frontier_table`, hand-rolled box-drawing, fixed
  widths, deterministic for tests). The "Fewest that work" line stays above it. A recommendation
  with no budget set no longer prints "budget: within n/a".
- **The TUI stays open after the search.** `_search_finished` enters a `results` mode when the
  report has a ladder: the ladder page lists the rungs as options; `1..N` opens a detail page —
  a per-SIM table (plan, cost, activation, legs served) with every purchase link on its own line
  below the table (intact and copyable; an elided purchase link is a dead link) — `b`/`Esc` goes
  back, `q` exits with the completed result and the CLI prints the report. Error or
  nothing-feasible results leave immediately as before; Ctrl+C on the results pages closes the
  browser without overwriting the finished result with a cancellation.

Tests: the diagnostic-display assertions moved to `render_console(rep, verbose=True)` (they test
the audit trail, which is now verbose-only); the assumptions test was re-pointed at the data
side (`…_stay_in_the_data_not_the_output`); `tests/test_wizard_tui.py` gained two results-flow
tests driving the real app headlessly with a small real `Report` fixture (ladder → detail →
back → exit, Esc-back, stray keys inert).

`pytest` 212 passed (2 new TUI tests, 12 re-pointed), `ruff check .` clean, offline.

---

## 2026-11-22 — Flying days are half-days: `--transfer-data`

Same trip as the runs above. The model knew two kinds of day — a charged day (full daily need)
and a transfer day (zero) — so a flight day, which still uses some data, was either over-priced
or unpriced. The ask: flying days should charge half, and a plan that pays for a flying day must
actually be switched on and valid on it.

`--transfer-data F` (0..1, default 0, shared by `recommend` and `recommend-wizard`, and saved in
itinerary files) makes each transfer day cost F× the daily need:

- **Charging.** A leg's own pre-days ride on that leg (`required_gb = (days + T×F) × rate`);
  a 0-day leg — the layover shape `--stop 'China 0 +1'` — charges its share to the next
  destination leg, whose plan activates on those days, or to the previous one when it is the
  trip's tail, which must then stay valid through the layover. Every charged gigabyte has a
  responsible plan; nothing is left unowned.
- **Coverage.** With F > 0 the engine checks, per plan/leg-set: the plan must be active from
  the first charged pre-day (which is exactly what `--activate-lead-days 0` violates — such
  options are rejected instead of quietly under-covered) and valid through the last charged
  tail day (this is what kills a 30-day plan ending the day before a charged layover). F = 0
  keeps every existing report byte-identical.
- **Disclosure.** The header gains "flying days: 0.5x the daily data need", the per-leg table
  shows the charge, a provenance note explains it, and each affected plan states the flying
  days it also covers in its verification assumptions.
- **Rejected alternative:** fractional day slots (`Taiwan 3.7`). A flying day is a whole
  calendar day with partial use; fractional indices would break the integer day model that
  activation and validity checks are built on.

The 34-day scenario now runs as one precise command instead of a bracket:
`'Taiwan 2 +1' 'Indonesia 14 +1' 'Thailand 5 +1' 'China 4 +1' 'Taiwan 3 +1' 'China 0 +1'`
with `--transfer-data 0.5` = exactly 30 GB. The 2× Tripuck Asia 20 GB/30d answer (£13.98) is
confirmed under the exact numbers: first copy needs 17.5 GB of 19.5, second 13.5 of 19.5, and
the second's validity reaches day 34 for the layover.

`pytest` 210 passed (8 new offline tests: charging into requirements, a plan dying on a charged
tail day, the pool being charged not just the header, the pre-day/lead-0 interaction, CLI
plumbing and out-of-range rejection, file round-trip with override, wizard plumbing),
`ruff check .` clean, offline. F = 0 verified unchanged across the whole pre-existing suite.

---

## 2026-11-22 — The ladder priced six rows but explained one: `--show-purchases`

Same 32-day, four-country itinerary as the entry below it. The new table priced all six ways
to buy the trip, but only the recommended row carried an install list — so "what does the
2-eSIM row actually buy?" meant re-running the tool once per row and diffing the reports.

`--show-purchases N[,N…]` or `all` (on both `recommend` and `recommend-wizard`) expands the
named rows directly under the ladder, in ladder order:

- The requested counts are resolved against the frontier before rendering. A count no
  feasible option buys is exit 2 naming the counts that do — not a silent no-op, and not a
  shorter list pretending to be complete.
- `Report.ladder_strategies` holds the live `Strategy` per count for the renderers. It is
  deliberately not serialized: `to_dict()` is unchanged, because the JSON already carries the
  same data as `purchase_frontier[].plans` (including the per-purchase `activation_day`), and
  `totals.show_purchases` records what the text output expanded.
- The expanded block reuses the recommendation's install list through the shared
  `_buy_lines()`. An alternative you are asked to weigh must be described in exactly the same
  detail as the answer — plan, provider, install day, legs, price, data, validity — or the
  comparison is rigged by formatting.

**Then the loose ends from the handoff were closed.**

- **Expanded rows now carry the same verification assumptions as the answer.** Activation
  timing, validity span, and an accepted speed cap were printed only under RECOMMENDED, so a
  capped alternative was disclosed as a ⚠ bit on its plan line and nothing more. The expanded
  rows (console and Markdown) now print the same `verification assumptions:` block, so the
  "accepted despite a speed cap" rationale is visible on the row that buys the capped plan.
- **The wizard path is tested end-to-end.** `cmd_wizard` forwards the flag (it validates at
  entry and `_run_engine` resolves against the real frontier), which the tests now prove: the
  wizard scenario prices exactly one rung — two purchases of the same Europe plan, whole-trip
  infeasible on data — so `--show-purchases 2` expands with the "buys the same plan more than
  once" assumption stated, and `--show-purchases 1` exits 2 with no report printed. This was
  the flag's most likely failure mode: accepted by the wizard, silently ignored.
- **`all` was decided uncapped.** The capped diagnostics lists cap because they are a constant
  tax on every report; `all` is an explicit request, the compact ladder table directly above
  the blocks already shows how many rungs exist, and capping would reintroduce the per-row
  re-run the flag exists to remove. Recorded in the README next to the flag.
- **The JSON shape is documented** (README, "The JSON report"): `purchase_frontier` rows,
  `plans[].activation_day` (`0` = the day before the trip starts), `totals.show_purchases`,
  and `purchase_policy` (how the recommendation was chosen, including `budget_over_convenience`).

`pytest` 202 passed in 86.00s (3 new offline tests: assumptions on an expanded row, an
accepted cap disclosed on the row that buys it, the wizard forwarding the flag and refusing an
infeasible count), `ruff check .` clean, offline. Console, Markdown and JSON checked against
each other.

---

## 2026-11-22 — The price of convenience: cheapest strategy for every number of eSIMs

Same 32-day, four-country itinerary as the 2026-11-21 entry. That fix made the Simvito
Asia plan *visible* — priced under diagnostics, and usable in a hybrid — but the report
still recommended five separate eSIMs (£17.12) next to a whole-trip plan at £24.69, with
nothing in between. Asked why not one SIM, the honest answer was that the engine could
not price two.

The three families were three searches, and each search had a structural ceiling:
`local_only` buys one plan per leg, `whole_trip` buys exactly one plan, and `hybrid` buys
**at most one** multi-country plan plus singles. So the reachable purchase counts were 1,
*n*, and whatever count one regional plan happened to leave behind. A 2-eSIM answer of
two regional plans covering different halves of the trip — usually the right answer for a
long multi-country trip — had no code path at all, and no rung of the ladder was priced.

Replaced the family enumeration with a purchase-count search:

1. `_cover_costs` — cheapest plan per leg set, then a superset-min over all 2^n sets. The
   step rests on a monotonicity that holds for both feasibility rules: a plan proven on a
   set is proven on any subset, because the data need is a sum over the set (shrinks) and
   activating at the earliest leg of the subset can only leave *more* validity than
   activating earlier still.
2. `_partition_frontier` — a DP over set partitions keyed by exact purchase count. Taking
   the lowest leg of each set as that group's anchor visits every split once rather than
   k! times: 3^n states, ~3s end-to-end on a 6-leg trip.
3. `_strategy_for_split` — reconstructs each row into a `Strategy`, labelled `whole_trip`
   (k=1), `local_only` (k=legs) or `hybrid` (between), so the existing three-family report
   contract and every renderer survive unchanged.

Above `_MAX_PARTITION_LEGS = 10` legs the split search is restricted to contiguous travel
windows (`_window_frontier`, disclosed in the notes and `totals.partition_search`) rather
than attempting 3^n.

Measured on the real itinerary, same cache, before and after — the endpoints reproduce the
old engine exactly, which is what made the swap safe:

| eSIMs | Cheapest | vs cheapest | | |
| --- | --- | --- | --- | --- |
| 1 | £24.69 | +44.2% | Tripuck Asia 50 GB / 90 days | was `whole_trip` |
| 2 | £18.63 | +8.8% | Simvito Asia 30 GB/20d + Tripuck Asia 20 GB/30d | **was unreachable** |
| 3 | £17.19 | +0.4% | Asia 20 GB/30d + Indonesia + SE Asia | **was unreachable** |
| 4 | £17.21 | +0.5% | one Taiwan plan for both visits + three more | **was unreachable** |
| 5 | £17.12 | — | what it recommends | unchanged |
| 6 | £18.70 | +9.2% | one plan per destination | was `local_only` |

So three eSIMs cost 40p more than five, and two cost £1.51 more — the trade-off a reader
was being asked to guess at. It is now a table in all three report formats
(`## Cost of convenience`, `purchase_frontier` in JSON), with the chosen row marked.

Recommendation policy stayed purely cheapest, deliberately, with two opt-ins: `--max-purchases N`
(hard limit; when nothing fits it recommends nothing and names the fewest purchases that do,
rather than quietly overshooting) and `--fewer-sims [PCT]` (fewest eSIMs within a tolerance
of the cheapest total, default 10% — absolute-fewest is not the goal: the 1-eSIM option here
is 44% dearer and should lose). Verified: `--fewer-sims` → 2 eSIMs £18.63; `--fewer-sims 3
--max-purchases 4` → 3 eSIMs with both notes; `--max-purchases 1` → nothing recommended.

One judgement call rather than a fix: a split may buy the same SKU twice. Two copies of a
plan are two legal purchases with separate activations, so the search allows it, but a
strategy that does so now says so in its assumptions instead of listing the same eSIM twice
silently. Preferring one copy over two belongs inside the DP and is left open (HANDOFF).

`pytest` 185 passed in 80.14s (6 new offline tests: ladder endpoints equal the named
families, a 2-purchase split of two regional plans, an unsatisfiable purchase limit, the
tolerance choosing and refusing, contiguous-window fallback), `ruff check .` clean, offline,
~2.9s per run on the warm cache. Console, Markdown and JSON checked against each other.

### Then reviewed against real data — a policy that reported a tolerance it did not meet

A reviewer agent was pointed at the diff with real data. Three of its findings were real bugs,
and the third is the kind that makes an article about this engine wrong:

**1. `--max-purchases` redefined the floor for `--fewer-sims`.** The tolerance ceiling was
`min(cost in pool) * (1 + pct)`, and the pool was already filtered by the limit. So
`--fewer-sims 10 --max-purchases 1` computed 10% of £24.69 — which is £27.16, *above* the
£17.12 cheapest — and then labelled a **+44.2%** recommendation as "fewest eSIMs within 10% of
the cheapest total", in the header, the note, and the JSON (`tolerance_met: true`). The floor is
now always the unrestricted cheapest; when nothing inside a limit clears the tolerance, a
distinct rule `fewest_within_limit` takes over and the report says "fewest eSIMs the 1-eSIM limit
allows (none of them are within 10% of the cheapest total)" with `tolerance_met: false`.

**2. Budget and convenience had no defined order.** `--fewer-sims` picked a 2-eSIM split costing
£18.63 while a £17.12 split sat on the shelf; against a £18 budget the report said "EXCEEDED" and
"no strategy was found within your budget", and relaxing the budget to £19 was the only fix —
relaxing it to £18.70 would not have helped, because the cheap answer was always under £18. The
rule is now explicit: a budget outranks convenience, a hard `--max-purchases` outranks a budget
(the limit is the point of the flag), and when a limit forces an over-budget recommendation the
budget line names the purchase count that *would* have fitted — "A 3-purchase strategy at £17.19
would fit — a purchase policy is what ruled it out, not a lack of options".

**3. Two more claims the data did not support.** The contiguous-window fallback (trips above 10
legs) said "the fewest purchases that work on this trip", which is an optimality claim made by a
function that deliberately drops non-contiguous splits — now "fewest purchases found". And
`vs_cheapest_pct` uses `None` for "no floor exists", which `r.get(...) or 0.0` turned into a clean
0.0 read as "cheapest"; the console printed `cheapest` with no marker at all, so a reader could
not tell the two apart. Null is now handled explicitly in both renderers.

Smaller ones from the same review: a vacuous note ("the fewest eSIMs within 10% ...: 1 instead of
1") when the tolerance happened to pick the cheapest split; the ladder not saying when a row buys
one plan twice (now a footnote plus `buys_same_plan_twice` in `--json`); and dead state
(`RecommendationEngine._frontier`, unread since `_budget_relaxation` was removed) deleted. The
2^n cover table is also gone from the fallback path — window mode reads the sparse candidate map,
so a 15-leg trip no longer allocates 32768 entries only to decline to use them.

**Found while verifying: a documented flag path that had never worked.** `--budget` with
`--itinerary` raised `AttributeError: module 'esimdb_checker.fx' has no attribute 'convert'` —
`cmd_recommend` called a function that does not exist. Two more bugs hid behind it: `Trip` is
frozen, so the follow-up `trip.budget = converted` could never have run, and `budget_currency`
defaulted to the `--currency` default (EUR) rather than the itinerary's own currency, so a bare
`--budget 20` against a GBP trip invented a conversion nobody asked for. Fixed by defaulting an
unnamed budget currency to the trip's, adding `fx.convert_between` (USD as the intermediate,
returning None when a side is missing so the CLI can refuse rather than guess), and rebuilding
the frozen trip with `dataclasses.replace`. This is the exact command the README suggested, so the
documentation had to change with it.

`pytest` 192 passed in 82.57s (7 new offline tests: the limit-and-tolerance interaction, the
vacuous note, budget precedence including the over-budget-under-a-limit message, `--budget` on an
itinerary file in both currency modes, and `convert_between`), `ruff check .` clean. Re-checked on
the real itinerary: the ladder still reads 1 £24.69 / 2 £18.63 / 3 £17.19 / 4 £17.21 / 5 £17.12 /
6 £18.70, and the default recommendation is still 5 purchases at £17.12 — the fixes changed what
is *claimed*, not what is *chosen*. (Those are lead-0 numbers; the default lead is now 1.)

### Installing before you fly: the lead-in day buys *fewer* eSIMs

Asked whether the usual habit of activating an eSIM the day before arrival — because there may be
no internet on arrival to install it — changes the optimal combination. It was not modellable:
every activation in the engine happened exactly on the day of arrival (`min(leg.start_day)`), so
the question could not be asked of it. Added `activate_lead_days` (CLI `--activate-lead-days N`,
0 on arrival at the time — 1 by default now, see the next subsection), routed through one `_activation_day(legs)` helper
used by the local candidates, the multi-leg candidates, the strategies, the diagnostics and the
assumption text, so no site can forget it.

The mechanism is worth stating precisely: **the lead costs validity, not data.** `required_gb` is
a sum over the legs a plan serves, and the lead-in day is not one of them — you are not roaming
yet. What changes is `activation_day + period_days - 1 >= leg.end_day`, which now has to hold one
day earlier, so every purchase needs `N` more days of validity than the days it is on the road.

Measured on the real itinerary, same cache:

| lead | cheapest | ladder | |
| --- | --- | --- | --- |
| 0 | **5 eSIMs £17.12** | 1:24.69 2:18.63 3:17.19 4:17.21 5:17.12 6:18.70 | Taiwan 10 GB/**5 Days** £2.86 + SE Asia 1 day £0.87 |
| 1 | **4 eSIMs £17.21** | 1:24.69 2:18.63 3:17.41 4:17.21 5:17.32 6:18.90 | the 5-day plan cannot span 6 days, so the 30-day one (£3.82) replaces it |
| 2 | **3 eSIMs £17.41** | 1:24.69 2:19.01 3:17.41 4:17.51 5:17.51 6:19.09 | an Asia 20 GB/30d plan absorbs Taiwan, Thailand and China |

Two things fell out that no one would have guessed:

1. **The optimum moves the wrong way from intuition.** Pre-arrival activation does not push
   towards more eSIMs, it pushes towards fewer — because the plans that become invalid are the
   cheap tight ones (5 days for a 5-day visit) that make many-purchase splits cheap, while
   long-validity plans absorb a free extra day. The recommendation went 5 → 4 → 3 as the lead
   went 0 → 1 → 2.
2. **A knock-on the engine found, not the reasoning.** The 30-day Taiwan plan that replaces the
   dead 5-day one also spans the trip's *second* Taiwan visit (travel days 2 and 30), so it
   deletes the separate 1-day SE Asia plan too. The 4-purchase answer had been sitting at £17.21
   all along, 9p above the old winner; the lead day did not create it, it removed the thing that
   was beating it.

`--fewer-sims` is untouched by the lead: still 2 eSIMs at £18.63 at lead 0 and lead 1, same two
plans, activation days moved 2→1 and 21→20. The 90-day whole-trip plan (£24.69) has validity to
spare, so its price never moves — which is a useful sanity check that the lead shifts only what
it should.

Disclosure: the report header gains `activation: N days before the first arrival each plan
serves`, each plan line prints the install day (including travel day 0 / negative, rendered as
"the day before the trip starts"), each strategy carries the assumption in words, and a note
states that data need is deliberately unaffected. Negative `N` is rejected before any network
work.

`pytest` 195 passed in 80.23s (3 new offline tests: the 3→2 purchase flip with the `buys one plan
twice` row that only the degenerate split produces, the header/note disclosure with the default
off, and the CLI flag reaching the engine plus its rejection of negatives), `ruff check .` clean.

---

### The lead became the default: `--activate-lead-days 1`

Asked whether the day-before install should be the default: yes — it is what actually happens.
Installing needs internet, and arrival does not promise any. Flipping a default is a bigger change
than it looks, so the same commit does the three jobs that make a default safe to own:

- **The engine and the CLI share one constant** (`_DEFAULT_ACTIVATE_LEAD_DAYS`) instead of two
  literals that can drift apart. The constructor now distinguishes `None` (use the default) from
  an explicit `0` (install on arrival); the `int(x or 0)` it replaced collapsed the two, which is
  the same bug class as "`--max-purchases 0` is a no-op".
- **The default is asserted by a test**, so reverting it is a deliberate act rather than drift.
- **Every documented number was re-measured, none scaled.** The sample trip's default answer moved
  from 5 purchases £17.12 to 4 purchases £17.21, the ladder to 3:£17.41 / 5:£17.32 / 6:£18.90, and
  `--budget 18 --fewer-sims` from 5 purchases to 4. README, ARCHITECTURE and the HANDOFF checks
  block quote re-run values, and the `--max-purchases 1` line there is corrected too — it claimed
  "nothing recommended" when the 1-eSIM answer has been £24.69 all along.

Blast radius on the suite: two assertions in 195. `short_by_days` went 2 → 3 (a 30-day plan
installed the day before reaches travel day 29, not 30), and the lead-disclosure test was renamed
to assert the new default. Everything else passed untouched, because nearly every fixture gives
plans validity to spare — tight-fitting plans are exactly, and only, what a lead touches.

Recorded in README Limitations: the clock is assumed to start at **installation**, the pessimistic
reading. A provider that starts validity on first connection to a supported network makes
pre-installing free, and for those `--activate-lead-days 0` is the accurate setting. The engine
cannot tell which kind a plan is; the provider's terms can, and the assumption line is where to
look them up.

## 2026-11-21 — Multi-leg plans were invisible: candidate generation fixed

Reported against a real 32-day, four-country itinerary (Taiwan → Indonesia → Thailand →
China, back to Taiwan, back to China): the report recommended five single-destination
plans and never mentioned *Simvito Asia (12 destinations) 50 GB / 30 days* at £18.94, which
is a viable purchase for most of that trip. It was not ranked lower — it was never a
candidate at all.

Three separate causes, all in the multi-leg candidate pass (`_regional_candidates`):

1. **A plan was only tried against the set of legs it is listed on.** A plan listed on all
   four destination pages had to be data-feasible *and* valid for all four. A 30-day plan on
   a 32-day trip fails that by two days, so it was deleted before the subset enumeration in
   `_evaluate` could find the 24-day window it does serve. Feasibility is now judged per leg
   set the plan would actually be bought for, and that leg set (`frozenset`) is the dedupe
   key; `_servable_scopes` keeps only the *maximal* servable sets — widening a set only
   raises the data need and lengthens the span validity must reach, so every servable set
   sits under a maximal one, and the existing subset re-pricing in `_evaluate` covers the
   rest for free.
2. **Repeat visits were excluded outright** (`distinct countries >= 2`). The trip visits
   Taiwan twice and China twice, so it bought two China plans where one 7-day plan covers
   both stays (China legs are travel days 26-29 and 31-32). A leg set now needs >= 2 *legs*.
3. **The travel-day range ignored transfer days.** `total_days` sums charged days, and the
   report printed `1–{total_days}` — "31 travel day(s)" for a trip whose last leg runs to
   day 32. `Trip.span_days` (charged + transfer) is what the console header, the leg table
   and the Markdown table now print; `total_days` keeps its meaning and is labelled
   "charged". JSON gains `span_days` alongside `total_days`.

Visibility also improved, because "why wasn't X suggested?" was unanswerable: two new
diagnostic buckets in `_diagnostics` (console, JSON and Markdown share
`_diagnostics_lines`) — `regional_near_matches` (listed on >= 2 *different* countries,
Enough data, too short for the calendar; `legs_run_to_day` + `short_by_days`, sorted
shortest shortfall first) and `regional_alternatives` (feasible for some leg set but not
bought by any winning strategy; sorted most-legs-first then price). Same-country pairs are
deliberately out of the near-match bucket: a plan too short for both visits is still fine
for one, and per-leg picks already price it.

Measured on the same itinerary file, old code stashed and re-run (`asia-2026.itinerary.json`,
31 charged days over 32, 46.5 GB, GBP, cache warm):

```
before   header "31 travel day(s)"  local_only £18.70 (6) RECOMMENDED
         whole_trip £24.69 (1)      hybrid £19.56 (5)
         Simvito Asia 50GB/30d: 0 mentions anywhere in the report
after    header "31 charged day(s) over 32 travel day(s)", leg table 1–32
         local_only £18.70 (6)  whole_trip £24.69 (1)  hybrid £17.12 (5) RECOMMENDED
         one China plan serves both China stays; saves £1.58 vs local_only
         Simvito Asia 50GB/30d £18.93 first in regional_alternatives, with the legs it
         would cover: Taiwan+Indonesia+Thailand+China+Taiwan (days 2-30) and
         Indonesia+Thailand+China+Taiwan+China (days 6-32)
         diagnostics: 3,170 multi-country calendar misses, 47 multi-leg alternatives
```

Six tests added (`tests/test_recommend.py`): the 30-days-on-a-32-day-trip window, one plan
serving two visits to the same country, a calendar-only multi-country miss being named, a
feasible-but-not-bought multi-leg plan still being listed, the transfer-day span in the
rendered report, and a 10-leg trip taking (and disclosing) the contiguous-window search.
`pytest` 179 passed in 80.71s, `ruff check .` clean, offline. A run against the warm
cache is ~3s (was ~3s before); `regional_candidates_considered` is now one plan per leg set
(49 here) with `regional_candidates_truncated: 0`.

---

## 2026-11-21 — Published to GitHub

Repository: **https://github.com/pseudobacon/esimdb-checker** — owner `pseudobacon` (the
authenticated GitHub account, confirmed with `gh auth status` rather than inferred from the Git
identity), **visibility PUBLIC**, default branch `main`.

Sequence, because it matters for who did what: on 2026-11-11 the work was committed locally as
`a8a80fd` but could not be pushed (no credentials on the machine — recorded in the entry below).
The user then installed `gh`, authenticated, created the repository and pushed it themselves as
`48daa0f`, which also swept up the in-progress lint fixes. Two things followed here: the remaining
43 `E501` findings were finished as `5b6315e`, and the visibility the user had asked for
(private) differed from what had been created (public) — raised explicitly, and the user chose to
**keep it public**.

Post-push verification, run after the push and not before (state at the `5b6315e` push; a
later docs-only commit moved the branch tip on from it):

```
git ls-remote origin refs/heads/main   5b6315e50e207a96b9669984a01cf1207e8f31a7
git rev-parse HEAD                     5b6315e50e207a96b9669984a01cf1207e8f31a7   MATCH
gh repo view ... visibility            PUBLIC        defaultBranchRef main
push                                   48daa0f..5b6315e main -> main   (fast-forward, no force)
working tree                           clean; no untracked non-ignored files
```

Exclusions verified against **GitHub's own tree** (`git/trees/<sha>?recursive=1`, 31 blobs), not
the local index — `itinerary.json`, `.cache/`, `report.md`/`report.json`, `.venv/`,
`__pycache__/`, `.pytest_cache/`, `.ruff_cache/`, `.env` are each **absent**. The full six-commit
history is on the remote: `0f63cac → 41227f6 → f0988ff → a8a80fd → 48daa0f → 5b6315e`.

Nothing was deleted locally to achieve that: `itinerary.json` (644 B) and `.cache/` (14 MB) are
still on disk, merely ignored. No secrets were found in any blob in history, so no rewrite was
needed and none was performed.

Two consequences of "public, no licence", both recorded in `docs/HANDOFF.md`: default copyright
applies (no reuse rights granted), and the missing `LICENSE` is now more visible rather than more
urgent to invent — the licence field stays removed until a choice is made deliberately.

Also corrected here: this log and `docs/HANDOFF.md` were written on 2026-11-11 but the session
resumed on 2026-11-21, so the dates on the sweep entry and the current-state checks were wrong.

---

## 2026-11-21 — Lint sweep completed

`ruff check .` (rules `E,F,W,I,UP,B`, line length 100) had been failing with **174 findings at
the baseline commit**. It now reports no findings. Done in two passes:

1. **Mechanical** — `ruff check --fix`: 144 fixes, almost all `Optional[X]` → `X | None` under
   `from __future__ import annotations`, plus import order and unused imports.
2. **Judgement** — 8 findings autofix refuses to touch, checked individually rather than
   blind-fixed:
   - `F841 low = text.lower()` in `filters.speed_cap_reasons` — genuinely dead: every text
     pattern is compiled with `re.I` and searches `text`, so the lowered copy was never needed.
     Removed, not renamed.
   - 4 × `E741` ambiguous `l` → `leg` in `recommend.py`.
   - 3 × `B007` unused loop variables → `_pid` / `_i` / `_plan` (kept positional structure).
3. **Line length** — the remaining 43 `E501` lines wrapped by hand: signatures split over lines,
   long f-strings split into implicitly-concatenated literals, three ternaries parenthesised, one
   trailing comment moved above its statement. Two long inline expressions were pulled into named
   locals (`served = ...` in the strategy list, `provider = sp.provider if hasattr(...) else ...`
   in the buy list) rather than wrapped mid-expression.

**Why the wrapping is safe.** Re-rendered the same 5-country itinerary with the pre-sweep code
(a `git worktree` checkout of `HEAD`, forced onto `sys.path` with `PYTHONPATH`) and with the
post-sweep code, both against the same snapshot cache so no network was involved:

```
JSON     25168 B  identical
console   6849 B  identical apart from the generation timestamp
Markdown  6259 B  identical apart from the generation timestamp
```

The first attempt at that comparison was worthless and quietly so: running HEAD's CLI from a
worktree still imported the editable-installed package (cwd is not a package root), so both runs
executed the *new* code and "agreed". Caught by printing `esimdb_checker.__file__`; the real
comparison forces HEAD with `PYTHONPATH`.

An automated scan of every implicitly-concatenated literal pair also flagged no doubled or lost
space at a join.

`pytest`: 173 passed after the mechanical pass, and 173 passed again with the full sweep in
place; `ruff check .` exits 0.

**Not done here:** `--fix --unsafe-fixes` was never run; the two findings it would have made
(mostly removal of seemingly-unused code) were left for a human. Also note this entry was
committed *after* the repository had already been created and pushed — see the next entry.

---

## 2026-11-11 — Publication preparation

### State reviewed before touching anything

Three commits existed (`0f63cac` baseline → `41227f6` → `f0988ff`), on branch `master`, with
**no remote configured** and 12 files modified but uncommitted (the interactive wizard and the
speed-cap/data-need refinement work). `itinerary.json` was the only untracked file — and it
holds real destinations and day counts, so it was never staged.

`AGENTS.md` and `docs/HANDOFF.md`, referenced by the working brief, did not exist and were not
in any commit; this change creates `docs/HANDOFF.md`.

### Security review

Scanned the worktree (tracked + untracked text files) **and every blob in the full history**
for API keys, secrets, passwords, private keys, and GitHub/Anthropic token shapes.
**No matches.** No `.env`, no stored credentials, no cookies, no browser profiles in the tree.
No history rewrite was needed or performed.

### Exclusions hardened

`.gitignore` gained explicit rules for the things a research tool accumulates but must never
publish: local itineraries (`itinerary.json`, `*.itinerary.json`, `itineraries/`, `trips/`),
generated reports (`report.md`, `report.json`, `*.report.*`), environment files and key material
(`.env`, `.env.*` with `!.env.example`, `*.pem`, `*.key`), browser profiles/session data, and
debug scratch (`*.log`, `*.out`, `scratch/`, `tmp/`).

Deliberately **not** ignored: `*.json` in general. Verified afterwards that a test fixture at
`tests/fixtures/keep.json` is still trackable, and that `git ls-files -i -c` is empty — i.e. no
already-tracked file was silenced by the new rules. Nothing was deleted from disk; the local
itinerary, `.cache/` snapshots and reports remain in place, merely untracked.

### Documentation

- **README**: test count corrected (it claimed 142; the suite is 173) and the duplicated
  suite-description paragraph merged; added an explicit **"No browser is required"** statement
  under Install (plus Python 3.10+); added a **Limitations** section covering research-only
  scope, undocumented upstream endpoints, coverage inherited from the site, the fact that speed
  caps are a *local predicate* (`verified: false`) rather than the site's toggle, averaging in
  the data model, ECB reference rates vs real charges, and what is not modelled at all
  (taxes, device bands, locks, tethering/voice policy, registration requirements); added an
  honest note that `ruff check .` currently fails with pre-existing style findings.
- **`pyproject.toml`**: corrected a false claim — the comment said playwright is "used only by
  the opt-in live smoke test", but no test carries the `live` marker and nothing imports
  playwright. The comment now states the extra is aspirational.
- **`docs/HANDOFF.md`** (new): compact current-state snapshot.
- **`docs/DEVELOPMENT-LOG.md`** (new): this file.

### Checks actually run

```
python -m pytest tests/ -p no:cacheprovider   173 passed in 88.55s        (pass)
python -m ruff check .                         175 findings, exit 1       (fail)
python -m mypy --version                       module not installed       (n/a)
```

The ruff failure is pre-existing style debt, not a regression: the same command on the
`HEAD` tree extracted to a clean directory reports **174** findings. It was left unfixed so the
publication diff stays reviewable; the sweep belongs in its own commit.

`mypy` is not configured, so no type check was claimed.

### Branch

Renamed `master` → `main` (only branch, no remote, no other refs to disturb) so the fresh
repository starts on `main`.

### Publishing: blocked at the time, then unblocked by the user

**At the time this entry was written, the repository had not been created and nothing had been
pushed.** This machine had no GitHub credentials of any kind:

```
gh                     command not found
GH_TOKEN/GITHUB_TOKEN  unset
~/.config/gh           absent
~/.git-credentials     absent      ~/.netrc absent
ssh -T git@github.com  Permission denied (publickey)   (no keys in ~/.ssh)
```

Authentication is required before any repository creation or push. Until it succeeds, no
commit hash, URL, or visibility should be recorded as the published state.
