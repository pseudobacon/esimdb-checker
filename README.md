# esimdb-checker

A local CLI that researches travel eSIM plans on **https://esimdb.com/** and recommends a
purchase strategy for a multi-destination itinerary. It is **research/recommend only** —
it never buys, activates, or modifies anything on the site.

> **Safety / scope.** This tool reads public data and prints recommendations. It performs
> read-only HTTP GET requests against the structured JSON endpoints the esimdb.com website
> itself uses. It does not log in, and it does not place orders.

## How it gets data (important)

`esimdb.com` is a **comparison site**: it lists data plans and links to the providers who
actually sell them — this tool reads those listings, it does not transact with anyone. The
site is a Nuxt app whose DOM is virtualized (only ~600 rows ever render, in an
order that is **not** a complete catalog). Following the task guidance, this tool does
**not** scrape the DOM. Instead it calls the **observed client JSON API** that the site
fetches during a normal page load:

- `GET /api/client/countries`        — all destinations (code, name, slug, region)
- `GET /api/client/regions`          — regions + their full country lists
- `GET /api/client/countries/<slug>/data-plans/folded?locale=en` — the structured plan
  catalog for a destination (capacity, period, multi-currency prices, speed limit,
  reduced speed, throttling, daily cap, tethering, provider, networks).

The folded plan payload is compact/positional (a `families` array + `rows` that reference a
family by index, plus a `providers` map). `src/esimdb_checker/catalog.py` parses it into
`Plan` objects.

**Coverage model.** A destination page only lists plans that are usable in that
destination, so a plan is verified to cover a leg if its id appears on *that leg's*
destination page. For a multi-destination trip, a plan covers the whole trip only if it is
listed on *every* destination's page — the **intersection** of the per-destination plan
sets — which is esimdb.com's own coverage assertion. Plan-name scope (e.g. "Europe",
"Global") is parsed separately only to label the scope and to flag ambiguous names
("partial" / "unverified"); it is never the authoritative gate.

**Speed caps.** Only plans throttled **from the first byte** are excluded by default;
a plan that throttles once its allowance is spent stays a candidate, because a plan that
already meets the trip's data need can never reach that throttle. Detection uses three
independent signals, so a plan hidden by the site's own "Hide plans with speed caps"
toggle is still caught:

| signal | meaning | default |
| --- | --- | --- |
| `reducedSpeed` | full speed, then throttled **after the allowance** | kept, flagged `⚠ then 128 kbps after the allowance` |
| `speedLimit` | a hard ceiling that applies immediately | excluded |
| `possibleThrottling` | the site's own "possible slowdowns" flag | excluded |
| throttling text in name/notes | e.g. "…then 384kbps", "after cap" | excluded (no field proves *when* it starts) |

The distinction matters most for "unlimited" plans: with no allowance to exhaust, a limit
is the product — an "Unlimited 5G" plan capped at 1 Mbps stays out. `--strict-speed-cap`
excludes after-allowance throttles too; `--include-capped` admits everything (flagged).

**Pricing & currency.** Prices are stored per currency (USD, EUR, GBP, JPY, …) exactly as
the site provides them. Every plan is converted to the requested `--currency` using the
**Frankfurter** API (European Central Bank reference rates, cached for 12 hours), with a
small built-in fallback table if FX is unavailable. Ranking, budget, and totals are all
compared in one currency; display shows the requested currency (USD in parentheses when it
differs).

More detail, exact filter rules, and limitations: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Install

```bash
uv sync                 # creates .venv; installs httpx + textual (dev: pytest, respx, ruff)
uv pip install -e .     # or: install the `esimdb-checker` console script
```

Then run with `.venv/bin/esimdb-checker …`, or `uv run esimdb-checker …`.

**No browser is required.** The tool reads the structured JSON that esimdb.com's own Nuxt
client fetches during a normal page load (see [How it gets data](#how-it-gets-data-important)),
so there is nothing to install or log into. The only terminal requirement is that the
`recommend-wizard` TUI needs a real terminal; without one it falls back to `--plain`.

Requires Python 3.10+.

## Usage

```bash
# Single country, 9 days, ~1.5 GB/day, in EUR
esimdb-checker recommend spain --days 9 --daily-data 1.5 --currency EUR

# Multi-destination trip: 4 days Spain, then an uncharged transfer marker, then
# 7 days France and 3 days Germany, with a total budget of 200 (in EUR)
esimdb-checker recommend --stop 'Spain 4' --stop '' --stop 'France 7' --stop 'Germany 3' \
    --daily-data 1.5 --currency EUR --budget 200

# Ask for GBP everywhere (validated: only real ISO codes are accepted)
esimdb-checker recommend spain --days 9 --currency GBP --budget 150

# Clean JSON on stdout, Markdown report in a file
esimdb-checker recommend spain --days 9 --daily-data 1.5 --json > report.json
esimdb-checker recommend spain --days 9 --daily-data 1.5 --md --out report.md

# Restrict to one provider and include speed-capped plans (flagged)
esimdb-checker recommend spain --days 9 --provider "Airalo" --include-capped

# Interactive itinerary wizard (in-place terminal UI, then the same report)
esimdb-checker recommend-wizard

# ... in a different currency, saving the itinerary for reuse later
esimdb-checker recommend-wizard --currency USD --save-file itinerary.json

# Reuse (and edit) a saved itinerary non-interactively
esimdb-checker recommend --itinerary itinerary.json
```

Destinations accept country **names**, **ISO codes**, or **slugs** (case-insensitive).
For the multi-leg form, each `--stop` is `'Country N'` (name/code/slug plus a day count);
a **blank** `--stop ''` is a transfer/overnight marker leg that is not charged, and
`'Country N +T'` adds *T* uncharged transfer days before that leg. The single-position
form (`recommend spain --days 9`) is a shorthand for one `--stop`.

**Currencies.** Prices, ranking, and the budget all use one validated currency. The
supported set is the Frankfurter/ECB list the tool can actually convert to:

> `AUD BRL CAD CHF CNY CZK DKK EUR GBP HKD HUF IDR ILS INR ISK JPY KRW MXN MYR NOK NZD PHP PLN RON SEK SGD THB TRY USD ZAR`

Codes are case-insensitive (`--currency gbp` works). An unsupported or numeric value
(`--currency 15`) is rejected at parse time with the supported list, and a saved itinerary
containing a bad currency is reported instead of guessed.

Browse and inspect:

```bash
esimdb-checker countries                  # list destinations (code/name/slug/region)
esimdb-checker countries --region europe --query "united"
esimdb-checker resolve "United Kingdom"   # resolve one name/code/slug token
esimdb-checker resolve IT
esimdb-checker plans spain --limit 25 --currency EUR
esimdb-checker fetch "https://esimdb.com/api/client/countries"
```

### `recommend` options

| Option | Meaning | Default |
| --- | --- | --- |
| `destinations` (positional, 0–1) | single destination (name/code/slug), used with `--days` | — |
| `--stop 'Country N'` | one itinerary leg; repeat for multiple (`''` = transfer leg, `'N +T'` = T flying days (charged at `--transfer-data`, so 0 by default), `'+T via Country'` = layover country on the flying day — see below) | — |
| `--itinerary FILE` | load a saved itinerary (from the wizard) instead of `--stop` | — |
| `--days` | length of the single positional destination | — |
| `--daily-data` | expected data per destination day, in GB (an `--itinerary` file's own value wins unless you pass this) | `1.5` |
| `--currency` | currency for prices, ranking, budget, and totals | `EUR` |
| `--budget` | optional total-trip budget | none |
| `--budget-currency` | currency `--budget` is expressed in (converted for comparison) | the trip's own currency |
| `--provider` | restrict to one provider (name or slug) | all |
| `--include-capped` | include every speed-capped plan, including always-throttled ones | off |
| `--strict-speed-cap` | also exclude plans throttled only after the allowance | off |
| `--max-purchases N` | recommend the cheapest strategy that buys at most N eSIMs | no limit |
| `--fewer-sims [PCT]` | recommend the fewest eSIMs within PCT% of the cheapest total | off (`PCT` 10) |
| `--activate-lead-days N` | install each eSIM N days before the first arrival it serves, and count validity from that earlier day | `1` (the day before; `0` = on arrival) |
| `--transfer-data F` | charge each transfer/flying day F× the daily data need (0..1); the serving plan must be active and valid on that day | `0` (no data on transfer days, or the saved file's value) |
| `--show-purchases N[,N…]` or `all` | also print the full buy list for those "Cost of convenience" rows, not just the recommended one | off |
| `--json` | print the full typed report as JSON to stdout | console text |
| `--md` | write a Markdown report (with `--out`, default `report.md`) | — |
| `--out FILE` | output file for `--md`, or for console text when `--md`/`--json` are absent; with `--json` also copies the JSON there while stdout stays clean | — |
| `--verbose` | include the audit trail in console/markdown output: diagnostics, speed-cap status, provenance/notes, snapshots (JSON is always complete) | off |
| `--save-itinerary FILE` | save the built itinerary to FILE (JSON) | — |
| `--overwrite` | allow saving to overwrite an existing file | off |
| `--refresh` | refetch even if a snapshot exists | cache on |
| `--data-dir` | where snapshots are stored (global flag, before the subcommand) | `.cache` |

`--json` and `--md` are mutually exclusive; an empty `--out` is rejected. Both exit 2
before any network work. The same global `--data-dir` / `--refresh` apply to `plans`,
`countries`, `resolve`, and `fetch`.

**Itinerary files** carry `stops` (each a `country`, `days`, `transfer_days`), plus
`daily_data_gb`, `transfer_data`, `currency`, and optional `budget`. An optional `notes`
list records trip facts that cost no days, and a stop's optional `via` list names layover
countries on its flying day. Both round-trip through the file and the wizard; both appear
as bullets in the `--verbose` report (and `via` also in the legs table):

```json
{
  "stops": [ { "country": "Indonesia", "days": 14, "transfer_days": 1, "via": ["Vietnam"] } ],
  "notes": ["Day 4: same-day connection via Hanoi"]
}
```

**`via` (layover coverage).** A stop can name the country of a layover on its flying day:
`--stop 'Indonesia 14 +1 via Vietnam'`. A layover costs **no days and no data** — the
flying day is already charged — but the tool's coverage rule still applies: any plan that
serves that leg must be **listed on the layover country's page too**, because that is the
eSIM you would be using on the ground there. A cheaper local plan that doesn't cover the
layover country is simply ineligible for the leg, which is what moves the ladder. If the
layover is just a same-day connection with no time on the ground, you can omit `via` and
note it instead.

### `recommend-wizard` (interactive)

An in-place terminal UI (built with [Textual](https://textual.textualize.io/)) for the same
itinerary model, then the same report:

```bash
esimdb-checker recommend-wizard                          # TUI (needs a terminal)
esimdb-checker recommend-wizard --currency USD           # offer USD first
esimdb-checker recommend-wizard --currency EUR --budget 200 --daily-data 2
esimdb-checker recommend-wizard --itinerary trip.json    # resume/edit a saved itinerary
esimdb-checker recommend-wizard --save-file trip.json    # save the confirmed itinerary
esimdb-checker recommend-wizard --plain                  # line-oriented fallback
esimdb-checker recommend-wizard --json > report.json     # interview on stderr, JSON on stdout
esimdb-checker recommend-wizard --md --out report.md     # write a Markdown report
```

Three named stages — **Destinations → Preferences → Review** — shown as a progress line:

1. **Destinations** — add a leg (destination, days in that country, transfer days), and
   repeat. Transfer days are asked **per leg** and are **never charged** (they still shift
   the travel-day spans shown in the table). Press `t` to insert a standalone uncharged
   marker leg between countries, `e` to edit the selected leg, `d` to delete it and `u` to
   undo the last delete. Nothing is searched until you continue.
2. **Preferences** — currency (defaults to `EUR`, validated against the supported list; a
   bad code keeps you on the same line with an explanation), total budget **in that same
   currency** (blank = no cap), then an expected-data level chosen with the arrow keys:
   *Economy 1 GB/day*, *Balanced 1.5 GB/day*, *Higher usage 2 GB/day* — with the resulting
   trip total shown (e.g. a 34-day trip at 2 GB/day is 68 GB).
3. **Review** — a read-only summary of what will be searched (legs, charged days,
   travel-day spans, required GB, currency, budget). `Enter` searches immediately — there is
   no "are you sure?" page — and the query runs **inside** this screen, so the legs stay
   visible with a progress line (`Searching esimdb.com for this itinerary...  8 s` /
   `China (4 of 4)`) instead of the terminal coming back. `s` writes the reusable JSON file.
   Nothing can be edited here: go back with `Esc` to change a leg. At the save prompt a path
   is used as given, a bare `y` (or Enter in the TUI) saves as `itinerary.json`, and `n`
   skips — yes/no answers are never turned into filenames.

**Keyboard only.** There are no buttons, and the terminal is never asked to capture the
mouse, so native drag-select and copy keep working inside the wizard (verified against a
pseudo-terminal: the byte stream contains no mouse-tracking sequence).

| Key | What it does |
| --- | --- |
| `↑` / `↓` (also `Ctrl+P` / `Ctrl+N`) | move the cursor over legs (itinerary stage — Review has nothing to select) |
| `Enter` | continue / confirm — submit the answer being typed; "yes" on a yes/no prompt; on Review it starts the search |
| `y` / `n` | yes/no prompts (`Enter` is yes, `Esc` is no, `↑`/`↓`/`←`/`→` work too) |
| `a` `e` `d` `t` `u` | add leg · edit selected leg · delete selected leg · insert uncharged transfer marker · undo the last delete — **itinerary stage only**; Review is read-only |
| `s` | save the itinerary (Review stage only) |
| `Alt+Left` | one step back, with every entered value kept (still bound; the hint line points at `Esc`) |
| `Esc` | cancel the answer being typed → back a stage → cancel the wizard (twice on the first stage) |

**After the search: the results page.** When the query finishes inside the interface, the
screen does not come back to the shell: it shows the same ladder table the console report
prints, with the rungs listed as options at the bottom. Pressing a rung's number (e.g. `2`)
opens a detail page for that strategy — a table of each SIM with its cost and the legs it
serves, plus the purchase link for every plan on its own line — and from
there `b`/`Esc` goes back to the ladder while `q` exits the wizard (the report is then
printed to the terminal as usual). `q` on the ladder page does the same. If the search
fails, or nothing feasible is found, there is nothing to browse and the wizard leaves as
before.

While an answer is being typed, letters, digits, arrows and `Backspace` edit the text:
the list commands are inert until the answer is submitted or cancelled with `Esc`, so a
destination containing `t` or `d` is typed normally. Overwriting an existing file is the one
prompt where `Enter` means *keep the existing file* — overwriting needs an explicit `y`.

The wizard always produces the same `Trip` the non-interactive path builds — the validation,
itinerary maths, saving, and recommendation are shared, never duplicated.

**Fallbacks and scripting.** The TUI is used only when stdin, stdout, and stderr are all
screens and `--json` is not requested. `--plain` (or piped stdout / redirected stderr /
`--json`) uses the line-oriented interview instead, with its questions on **stderr** so
stdout can carry clean JSON. If stdout is not a screen, the plain interview starts
automatically. If the TUI cannot start at all, the wizard says so and falls back to plain
mode. With no interactive stdin **and no** `--plain`, it fails immediately (exit 2) and
prints the non-interactive equivalents (`recommend --stop …` / `recommend --itinerary …`);
with `--plain` explicitly requested, a pipe or file of answers is read instead, ending
cleanly at EOF.

In the plain interview the menu words (`d`/`add`, `t`/`transfer`, `e`/`edit`, `r`/`remove`,
`n`/Enter to finish) are matched as **whole words**, so a country is never mistaken for a
command — typing `Thailand` adds a Thailand leg, it does not mean `[t]ransfer`. Anything
that is not a menu word is resolved as a destination name, ISO code, or slug.

| Option | Meaning |
| --- | --- |
| `--itinerary FILE` | start from a saved itinerary and edit it |
| `--currency` | currency offered first (validated; default `EUR`) |
| `--budget`, `--daily-data` | prefill those answers |
| `--plain` | force the line-oriented interview |
| `--save-file FILE`, `--overwrite` | save the confirmed itinerary |
| `--provider`, `--include-capped`, `--strict-speed-cap`, `--refresh`, `--data-dir` | same meaning as for `recommend` (`--data-dir` is global: put it **before** the subcommand) |
| `--json`, `--md`, `--out` | shared output options (see above) |

### Reading a recommendation

`recommend` prices every number of eSIMs and recommends the cheapest feasible option
(ranked in the requested currency). The three strategy families are labels over that
ladder rather than three searches:

- **whole-trip** (1 eSIM) — a single plan listed on every destination's page, activated once.
- **hybrid** (2 to one-less-than-legs) — any other split, including two multi-destination
  plans covering different halves of the trip. Two visits to the same country are two
  legs, so one longer plan can serve both; a plan too short for the whole trip can still
  serve a window of it.
- **local-only** (one per destination) — the cheapest feasible plan for each leg.

The report prices the rungs in between as one boxed table, so the price of not carrying
five QR codes is visible instead of guessed (the recommended rung is marked `▸`):

```
Fewest that work: 1 eSIM for £24.90 (+126.6% vs cheapest)
┌───────┬────────┬─────────────┬─────────────────────────────┐
│ eSIMs │ Total  │ vs cheapest │ What it buys                │
├───────┼────────┼─────────────┼─────────────────────────────┤
│     1 │ £24.90 │     +126.6% │ Astaroam 50 GB/90d          │
│     2 │ £13.73 │      +24.9% │ regional + local            │
│     5 │ £10.99 │     cheapest │ ▸ locals for all 5 stays   │
└───────┴────────┴─────────────┴─────────────────────────────┘
  (▸ = recommended)
```

That trip buys 5 eSIMs for £10.99 by default; one would cost £13.91 more. Ask for fewer:

```bash
esimdb-checker recommend --itinerary trip.json --fewer-sims       # fewest within 10% of cheapest
esimdb-checker recommend --itinerary trip.json --fewer-sims 3     # tighter tolerance
esimdb-checker recommend --itinerary trip.json --max-purchases 2  # hard limit, whatever it costs
```

The ladder prices six ways to buy the trip, but the report used to spell out an install list for
one of them — so comparing rows meant re-running the tool once per row. Name the rows instead:

```bash
esimdb-checker recommend --itinerary trip.json --show-purchases 3      # what the 3-eSIM row buys
esimdb-checker recommend --itinerary trip.json --show-purchases 2,4
esimdb-checker recommend --itinerary trip.json --show-purchases all
```

Each named row gets the same detail as the recommendation — plan, provider, install day, which
legs it serves, and price, data and validity — because an alternative you are being asked to
weigh should not be described in less detail than the answer. It changes nothing about what is
recommended; a count nothing feasible buys is an error naming the counts that do exist.
`all` expands every rung and is deliberately not capped: unlike the capped diagnostics lists,
it is an explicit request, and the compact ladder table above the blocks already shows how
many rungs there are.

**The default report is the answer, not the audit trail.** The legs table, the ladder
(every multi-plan rung labelled by shape — `regional + local`, `2 locals + regional` —
rather than a string of product names), the named buy lists (with `--show-purchases`,
one dotted line per plan: serves · price · data · days), and the recommendation. The
audit trail — the itinerary parameter bullets, diagnostics (filtered/excluded plans,
near-misses, cheaper-looking alternatives), the speed-cap handling status, provenance
notes, snapshot hashes, and the no-budget line — is restored with `--verbose`, for console
and Markdown alike. The verification assumptions (activation timing, validity span, any
accepted speed cap) are no longer printed at all in console/Markdown: they remain in the
JSON record, where a machine can check them.

```bash
esimdb-checker recommend --itinerary trip.json --verbose   # the full report again
```

**Installing before you fly is the model, and it changes the answer.** An eSIM needs internet to
install and arrival does not guarantee any, so a plan is assumed to be installed the day before
the first arrival it serves — on the flight, at the hotel, at home (`--activate-lead-days N`,
default 1). That costs **validity, not data**: the allowance still only has to cover the days on
the road, but the validity window starts early and every purchase needs one more day of it. This
cuts against intuition, because the plans that die are the cheap short-validity local ones that
make many-eSIM splits cheap:

| install lead | cheapest answer | why it moved |
| --- | --- | --- |
| `--activate-lead-days 0` (on arrival) | 5 eSIMs, £17.12 | includes a Taiwan 10 GB/**5 Days** plan (£2.86) and a 1-day SE Asia plan (£0.87) |
| **1 (default)** | **4 eSIMs, £17.21** | the 5-day plan cannot span 6 days of validity, so the 30-day one (£3.82) replaces it — and covers the trip's *second* Taiwan visit as well, deleting the 1-day plan |
| `--activate-lead-days 2` | 3 eSIMs, £17.41 | an Asia 20 GB/30d plan absorbs the Taiwan, Thailand and China visits |

One extra day of slack buys **fewer** eSIMs. The convenience options survive it (still 2 eSIMs at
every lead — £18.63 up to 1 day, £19.01 at 2) because those plans had validity to spare; a
long-validity plan absorbs a lead-in day for free.

```bash
esimdb-checker recommend --itinerary trip.json --activate-lead-days 0   # install on arrival
```

The report header states the lead, and each plan's exact activation day stays in the JSON
(and in the strategy assumptions) — including travel day 0, meaning "the day before the trip
starts" — so two runs cannot be compared without noticing the assumption. `--activate-lead-days 0`
reproduces results from before this became the default.

**Flying days are half-days, if you say they are.** A leg's transfer days (the `+N` in
`--stop 'Country N +N'`, or a 0-day tail leg for a layover) used to mean *zero* data: real, but
free. On a flight day you still use some data — half a day's worth is a good guess — so
`--transfer-data 0.5` charges each transfer day at half the daily need. The charge lands on the
plan that is active on that day: a leg's own pre-days ride on it (its plan activates there), and
a tail layover rides on the previous leg, which must then stay valid through the layover. The
serving plan's allowance shrinks by exactly the charge, and the report says so in the header,
the per-leg required data, a provenance note, and each affected plan's assumptions. The default
stays 0, so existing reports are unchanged; `--transfer-data` with `--activate-lead-days 0`
interacts honestly — installing on arrival leaves a charged flying day with no active plan, and
such options are rejected rather than quietly under-covered.

```bash
# one flying day before Thailand, charged at half: 'Thailand 5 +1' --transfer-data 0.5
esimdb-checker recommend --itinerary trip.json --transfer-data 0.5
```

**How the required data is calculated.** The requirement is computed **per leg**, exactly, and
never as "trip days × daily rate". Each leg is its charged days plus its flying days at the
transfer fraction:

```
required_gb(leg) = (days + transfer_days × transfer_data) × daily_data_gb
trip required    = the sum over legs
```

Read the itinerary table with that formula and every number follows:

| Column | Meaning |
| --- | --- |
| **Days** | charged days in the country — the `N` in `--stop 'Country N'` |
| **Travel days** | the calendar slots the stay occupies, arrival → departure. The leg's **flying day sits immediately before this range**, so it is a real slot in the trip but is not inside the leg's own span |
| **Required data** | `(days + transfer_days × transfer_data) × daily_data_gb` for that leg |

A four-leg Asia trip at `--daily-data 1 --transfer-data 0.5` (one flying day per leg):

```
Indonesia   (14 + 1×0.5) × 1.0 = 14.5 GB      Thailand   (5 + 1×0.5) × 1.0 = 5.5 GB
China       ( 6 + 1×0.5) × 1.0 =  6.5 GB      Taiwan     ( 1 + 1×0.5) × 1.0 = 1.5 GB
                                              TOTAL 26 charged days + 4 half-days = 28 GB
```

The **TOTAL row counts charged days** (26) but its data column includes the half-days, which is
why the total is 28 GB and not 26. It is also not 39 GB (`26 × 1.5`): that trip's saved file
asks for **1.0** GB/day, and at 1.5 GB/day the four flying days would each cost 0.75 GB, making
it **42 GB**, not 39.

**A saved itinerary file's `daily_data_gb` and `transfer_data` win over the command line.**
`--daily-data` and `--transfer-data` default to *unset* rather than to 1.5/0, so running
`--itinerary trip.json` cannot silently re-price the trip you saved. Passing either flag
explicitly does override the file — that is the way to re-check the same trip at a different
appetite (`--itinerary trip.json --daily-data 2`). Every input is echoed in the report, so a
surprising total can always be checked against the formula.

A **layover (`via`) never adds data or days** — it only constrains which plans may serve the leg.

**Data units.** esimdb.com is a comparison site: it does not sell plans, it links to the providers
who do. Providers quote their GB allowances using the **provider convention, 1 GB = 1024 MB**. The
API gives each plan a raw number (`capacity_mb`) but **no explicit unit flag**, and its encoding is
not guaranteed (a "30 GB" plan usually arrives as `capacity_mb: 30000`, but some listings store the
bare figure, `30`). So the number alone does not decide the unit — a magnitude-only rule ("1500
generally means 1.5 GB") would silently read a "1500 MB" package as 1536 MB. Instead the tool
resolves the unit by precedence, in `src/esimdb_checker/units.py`:

1. **Explicit source unit** — a structured unit field, if a future payload exposes one.
2. **The title's stated allowance** — the plan name is the listing's display string ("30 GB",
   "1.5GB", "500 MB", "1 GB/day") and, when it states a quantity, is authoritative. The raw
   `capacity_mb` is preserved and cross-checked; a mismatch is flagged, not silently resolved.
3. **Documented provider research** — only when the title carries no quantity: an exact
   (provider, title, raw capacity, period) match in `units.PROVIDER_RESEARCH`, a curated table of plans
   whose provider's own public listing states the allowance for that exact plan. Each entry records the
   source URL, the date fetched, and the verbatim listing line, so the promotion stays auditable;
   magnitude alone never justifies an entry.
4. **A conservative fallback** — only when the title carries no quantity and no research entry
   matches: below 1000 is read as MB,
   a whole multiple of 1000 as GB, and anything else (e.g. a bare `1500`) is **genuinely ambiguous** —
   it is kept raw, marked unverified, and excluded from the recommendation rather than guessed.

Whatever the unit, the normalized allowance is provider-convention MB with exact decimal arithmetic
and both feasibility gates go through it: a "30 GB" plan is evaluated as **30720 MB**, a "1500 MB"
package as **1500 MB** (never 1536), and a 1.5 GB/day requirement as **1536 MB/day**. Reports show
the provider-advertised allowance exactly as listed ("30 GB", "1500 MB"), so "28 GB needed" against
a plan sold as "30 GB" is a like-for-like comparison with 2 GB (2048 MB) to spare. The JSON output
records, per plan, the raw value, the resolved unit, how it was resolved (`explicit` / `inferred` /
`researched` / `unverified`), its confidence, and the normalized allowance. This is an assumption about the units
providers advertise, not a guarantee of what a carrier bills or what your device can use.

`--budget` is read in the trip's own currency — for `--itinerary`, the currency saved in the
file, not the `--currency` default — so `--budget 20` against a GBP itinerary means £20. Pass
`--budget-currency` when it is something else; the conversion goes through USD and reports
which side was missing if it cannot be done.

Each plan shows its activation day, which legs it serves (and their travel days), and any
assumptions (e.g. a validity that must span the legs). A plan must be **data-feasible** and
**valid** (not expire before the legs it serves end) to be used for those legs.
Speed-capped plans and unpurchasable plans are never silent — always-throttled plans
appear in `excluded_always_throttled` (with `excluded_always_throttled_total` for the true
count) and unpurchasable ones in `unpurchasable_excluded`; plans kept only because their
throttle waits for the allowance are counted in `after_cap_admitted` and flagged per row; a
data-feasible-but-too-short plan is surfaced under `near_matches`. For multi-destination
plans there are two more buckets: `regional_near_matches` (listed on two or more countries,
enough data, but the listed period ends before the legs it is listed on do — with
`short_by_days` saying how far short) and `regional_alternatives` (feasible for some legs,
but not bought by any winning strategy — so a pricier whole-trip plan, or one covering a
different window of the trip, stays visible instead of being silently outranked). With
`--budget`, the `budget_status` section reports whether
the cheapest strategy is within budget (and, if not, the compound 10% steps needed to relax
it).

### The JSON report

`--json` prints the full typed report to stdout (the interview questions, if any, go to
stderr). The fields added for the ladder and for `--show-purchases`:

- `purchase_frontier` — one object per feasible number of eSIMs, in count order:
  `purchases`, `total_cost`, `currency`, `family` (`whole_trip` / `hybrid` / `local_only`),
  `vs_cheapest` and `vs_cheapest_pct` against the cheapest rung, `recommended` (true on the
  chosen rung), `buys_same_plan_twice`, and `plans` — one entry per purchase with `name`,
  `provider`, `price`, `currency`, `legs` (destination names) and `activation_day` (the travel
  day that purchase is assumed to be installed on; `0` means the day before the trip starts).
  The expanded "What N eSIMs would buy" blocks in console/Markdown are rendered from these
  rows — the JSON carries the same data, not a separate listing.
- `totals.show_purchases` — the counts `--show-purchases` asked for, in ladder order; empty
  (or absent) when the flag was not given. It records what was requested so a saved report
  says what its text output expanded.
- `purchase_policy` — how the recommendation was chosen: `rule` (`cheapest`, `fewer_purchases`,
  `fewest_within_limit`, or `max_purchases`), the tolerance/limit it ran under, and
  `budget_over_convenience` when the budget refused the convenient option and bought the
  cheapest instead.

```json
{
  "purchase_frontier": [
    {"purchases": 2, "total_cost": 18.63, "currency": "GBP", "family": "hybrid",
     "vs_cheapest": 1.42, "vs_cheapest_pct": 8.2, "recommended": false,
     "buys_same_plan_twice": false,
     "plans": [
       {"name": "…", "provider": "…", "price": 9.31, "currency": "GBP",
        "legs": ["Spain", "France"], "activation_day": 0},
       {"name": "…", "provider": "…", "price": 9.32, "currency": "GBP",
        "legs": ["Japan"], "activation_day": 10}
     ]}
  ],
  "totals": {"show_purchases": [2]},
  "purchase_policy": {"rule": "cheapest"}
}
```

## Testing

```bash
uv run pytest                 # 233 offline tests (mocked API + headless TUI), no network
uv run ruff check .           # lint - clean, exit 0
```

The suite runs offline: `respx` mocks the observed API with synthetic folded payloads,
covering parsing, country/region resolution, the itinerary/stop model, speed-cap detection,
the three strategy families (dedup, validity, budget, provider filter), and the CLI.
`tests/test_robustness.py` pins the fetch/cache failure paths (retry policy, a damaged
snapshot or FX cache, engine reuse) and checks the long-trip search against brute force. No test
touches esimdb.com, and no personal itinerary is needed. The
wizard is covered twice: `tests/test_wizard.py` drives the plain front-end with scripted
input, `tests/test_wizard_tui.py` drives the real Textual app through `App.run_test`
(Textual's headless Pilot: named keys, no mouse at all), and `tests/test_cli_wizard.py`
drives the CLI wizard path — including the output modes — through a fake TTY. The TUI tests
pause briefly after each key because Textual batches a submitted answer with the repaint that
follows it; that is why the suite takes ~90 s instead of a few seconds.

`ruff` (rules `E,F,W,I,UP,B`, line length 100) reports no findings. The sweep of pre-existing
style debt is recorded in `docs/DEVELOPMENT-LOG.md`; it was verified behaviour-neutral by
rendering the same itinerary with the pre- and post-sweep code and diffing the console, JSON
and Markdown output (identical apart from the generation timestamp).

### Verified in a terminal

Headless widget tests cannot see what a terminal actually shows, so the wizard was also
driven inside a **real pseudo-terminal** (`pty.fork()` + a 104×34 window, output
reconstructed through the `pyte` emulator, and the child's exit status reaped). One keyboard
only, one keystroke per write: add legs with per-leg days and transfer days, insert a
transfer marker, edit a leg, decline a delete, currency, budget, `↓` to the data level,
`Alt+Left` back to the itinerary, `s` to save, Enter to search. That check confirmed:

- the alternate screen is entered **and left** (`?1049h` / `?1049l`), and **no mouse-tracking
  sequence is ever sent** (no `?1000h`/`?1003h`/`?1006h`/`?1015h`), so nothing can be
  clicked and native terminal selection/copy keeps working;
- `Alt+Left`, sent as the bytes a terminal really emits (`ESC [ 1 ; 3 D`), walks back from
  Preferences to the itinerary with the legs intact;
- the interview exits 0, the report is printed **once** on the normal screen afterwards —
  legs, charged days, travel-day spans, required GB, chosen currency, and provenance — and
  the shell prompt is usable afterwards (cancelling exits 2 and prints no report);
- confirming the search does **not** drop back to the shell: one Enter on Review starts it
  (no confirmation page) and the legs stayed on screen with a live progress line
  (`Searching esimdb.com for this itinerary...  8 s` and `China (4 of 4)`) while the query
  ran; no `Searching…` line was ever printed into the terminal afterwards.

It also found a real defect no headless test could see: an answer field that is un-hidden
and re-focused inside the same input batch silently swallowed the first characters typed
after a key like `a`. The field now stays in the layout (only `disabled`/focus toggle), and
keys that arrive before focus lands are applied by the app instead of dropped — both
regression-tested in `tests/test_wizard_tui.py`.

What was **not** verified: this environment has no human-observable display, so colours,
spacing and resize behaviour were not eyeballed. Everything else here is machine-checked.

### Verified commands

These were run against the live site (results depend on current prices):

```bash
# 1. Interactive wizard: change the currency, arrow-key to 2 GB/day, save, get a report
esimdb-checker recommend-wizard --currency USD --save-file trip.json

# 2. Same itinerary, resumed and edited in the wizard
esimdb-checker recommend-wizard --itinerary trip.json

# 3. Plain fallback (same questions, no terminal UI) and clean JSON
esimdb-checker recommend-wizard --plain < answers.txt   # explicit --plain reads a pipe
esimdb-checker recommend-wizard --json > report.json     # questions go to stderr

# 4. Reports in every format
esimdb-checker recommend-wizard --md --out report.md
esimdb-checker recommend --itinerary trip.json --json | jq '.recommended.total'

# 5. Non-interactive equivalents (no terminal required)
esimdb-checker recommend --stop 'Spain 4' --stop 'France 7' --currency GBP --daily-data 2
esimdb-checker recommend --itinerary trip.json --currency EUR --daily-data 1

# 6. Invalid input is reported, never guessed
esimdb-checker recommend spain --days 4 --currency 15      # exits 2, lists supported codes
esimdb-checker recommend --itinerary itinerary.json        # "currency": "15" -> explained
```

Live verification of the recommendation data itself:

```bash
uv run esimdb-checker recommend spain --days 9 --daily-data 1.5 --currency EUR
```

## Limitations

Worth knowing before acting on a report:

- **Research only.** It never buys, reserves, or activates anything, and it never checks your
  device. Prices and availability are those *listed at capture time* — confirm on the site
  before purchasing.
- **Undocumented upstream.** Data comes from esimdb.com's public Nuxt JSON endpoints. They are
  not a public API: they can change shape or disappear without notice, at which point the
  parser needs updating (`snapshot_manifest` in each report records exactly what was read).
- **Coverage mirrors the site.** The authoritative coverage gate is "this plan is listed on that
  destination's page". A plan esimdb.com does not list is invisible here, and a plan the site
  lists incorrectly is believed.
- **Speed caps are a local predicate, not the site's toggle.** `speed_filter_status` in every
  report says `mode: local_predicate, verified: false` — the site's own "Hide plans with speed
  caps" toggle was never exercised, so treat the filter as a safeguard, not a guarantee. A
  throttle that starts only after the allowance is spent is accepted on the reasoning that a
  plan which already covers the trip's data need never reaches it; unusual usage patterns can
  break that assumption.
- **Data need is an average.** `daily_data_gb × days` assumes even daily use; it does not model
  hotspotting, downloads, or a single heavy day on a daily-cap plan.
- **Validity is calendar arithmetic from the listed period.** A plan is installed once, `N` days
  before the earliest leg it serves (default 1, because installing needs internet that arrival may
  not provide), and must still be valid when the last leg it serves ends. Plans whose period is
  unknown (`period_days == 0`) are used only with an explicit assumption recorded in the report.
  The clock is assumed to start at **installation**, which is the pessimistic reading: some
  providers start validity on first connection to a supported network, in which case the lead-in
  day costs nothing and `--activate-lead-days 0` is the accurate setting. The provider's own terms
  decide, and they are quoted on each assumption line.
- **Currency is ECB reference data, not your bank.** `--currency` converts with Frankfurter
  (ECB reference rates, cached 12 h). It ignores card fees, spreads, and the provider's billing
  currency, so totals are comparable but not what you will actually be charged.
- **Not modelled:** taxes, device compatibility/network bands, eSIM support, carrier locks,
  tethering and voice policy, real-name registration requirements (some destinations require ID
  registration before an eSIM works), fair-use policies, and refund terms.

## Reproducibility

Every HTTP response body (countries, regions, each destination's plans, and the FX rate) is
snapshotted to `.cache/` (raw bytes + a manifest with URL, fetch time, SHA-256, and
byte size). Each report records the exact snapshot paths, hashes, and fetch timestamps it
used, so a recommendation can be reproduced offline from the captured data (rerun with
`--refresh` to refresh). The FX rate is cached for 12 hours and is also cited in the
report.

Destination catalogs are fetched a few at a time (4 concurrent requests), and progress is
still reported in itinerary order. Rate limits and server errors (429/5xx) and network
failures are retried with back-off, while a 403/404 fails at once. A truncated or corrupt
snapshot is refetched rather than failing the run. A malformed FX response or cache file
leaves the rate unavailable, so cross-currency plans are marked not price-comparable
instead of crashing the run.
