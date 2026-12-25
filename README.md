# Personal Finances Tracker

A local Streamlit app for two people that replaced a finance-tracking Excel.
It answers one question: **did we invest what the plan said this year?** So it
tracks **contributions vs goal**. You enter income; the budget, the goal, and
the plan-vs-actual comparison are derived from it. Balances are never entered,
and money is never grown at an assumed return.

New here? **[docs/how-it-works.md](docs/how-it-works.md)** is the 5-minute,
no-jargon guide.

## Run it

```sh
uv sync
cp .env.example .env          # set DATA_DIR to your data folder
uv run streamlit run app.py   # http://localhost:8501/?profile=rv
uv run pytest                 # tests
```

Python 3.14, pinned in `.python-version` so a system upgrade can't break the
environment. The app listens on `localhost` only (`.streamlit/config.toml`).
`app.py` is the entry point; pages are wired with `st.navigation`.

## Data

Plain CSV/YAML in a folder **outside the repo** (`DATA_DIR` in `.env`, never
committed), re-read from disk on every render. No database, no caching.

| File | What it holds | Written by |
|---|---|---|
| `config.yaml` | `categories` | hand |
| `profiles/<key>.yaml` | `name, birth_year, forward_increment_pct, default_target` | hand |
| `income.csv` | monthly `salary / bonus / other`, `job_change` flag | Income page |
| `contributions.csv` | what was invested, per year and category, with `notes`, `last_change` and the hidden `details` record | Investments page, importer |
| `targets.csv` | per-year target-allocation overrides | Budget page |
| `adjustments.csv` | `opening_corpus`, `emergency_fund` per person | Investments |
| `changes.jsonl` | append-only audit log of every save | every save |

The minimum to start is `config.yaml` + one profile; scaffold both with
`uv run python scripts/init_data_dir.py <path>`. The CSVs appear on first save.

**Every save** validates first and refuses bad input with a message. Checks:
numeric, non-negative (except income's *other*, which may go negative for a
tax payment or clawback), known categories and profiles, no duplicates, and %s
that sum to 100. Each CSV is replaced atomically (temp file + `os.replace`).
Each accepted save then appends the rows added and removed to `changes.jsonl`.
If only that audit write fails, the page says *saved, but not audited*. Every
editor also checks whether the data on disk changed since it opened (say, from
another tab). If you hadn't typed anything it refreshes quietly; if you had, it
reloads with a warning instead of overwriting.

**Zerodha import:** `uv run python scripts/import_tradebook.py <tradebook.csv>
--profile <key> --year <year>` collapses one year of fills into one net
(buys − sells) contribution row per category. Fund units on the stock segment
are recognised by ISIN (`INF…`), so gold, silver and liquid ETFs go to Gold or
arbitrage / debt, not stocks. F&O and other segments are refused. It uses the
same validation and audit path.
Add `--dry-run` to preview or `--replace` to overwrite an existing row.

**Zerodha summary:** `uv run python scripts/zerodha_summary.py <tradebook.csv>...`
is read-only. It takes any mix of equity and MF exports (overlaps are
de-duplicated) and prints buys, sells and net per year, `--by month` or
`--by symbol`, optionally within `--year` or `--from`/`--to`.

## People

One person at a time, chosen by URL: `?profile=rv` or `?profile=cheeni`. It
sticks across pages. There's no switcher and no name on screen; each person
has their own accent colours. Year pickers run from 2023 to the current year.

`?profile=household` (teal) is both people combined. It isn't a profile file;
it sums the real people. It only reads, so its only page is the
Dashboard: income, budget and investments are edited per person.

Every page shows, under its title, when that person (or, for the household,
anyone) last saved data, from `changes.jsonl`.

## Pages

| Page | Question it answers | Writes |
|---|---|---|
| **Dashboard** | Where am I overall? What's needed to be on plan by December, tiles, the year-on-year journey, your mix vs the plan, health nudges | nothing |
| **Income** | What did I earn? 12-month grid per year; a new year pre-fills last year's latest salary | `income.csv` |
| **Budget** | How does income split, and where should the investment go? | `targets.csv` (allocation editor) |
| **Investments** | Record what went in; how does it compare with the plan? | `contributions.csv`, emergency fund held, opening corpus |

## The model

- **Budget** is derived, never stored. The first *earning* year splits income
  by the base split (needs / wants / investment). Each later year carries last
  year's rupees forward and splits only the **raise**, by that person's
  increment split, which tilts toward investing. A year with an income drop
  scales every bucket down proportionally. A zero-income year gets no row, and
  neither does a past year that was never entered.
  Projects from the current year to the current year + 3 at `forward_increment_pct`. The splits live
  in `config.py` (`DEFAULT_BASE_SPLIT`, `PROFILE_INCREMENT_SPLITS`), and the
  Budget page prints the active person's. A person can instead have a split
  per period (`PROFILE_INCREMENT_SPLIT_PERIODS`, keyed by each period's first
  year), so a new split applies from a chosen year and never rewrites past goals.
- **Goal** for a year = its investment amount × target % per category. A
  saved allocation carries forward until a newer year replaces it.
- **Catch-up** = the lump sum that, invested today, erases every *past* year's
  shortfall in plain rupees (no growth). The current year's gap is "left to
  go", not catch-up. Investing beyond this year's goal pays the catch-up down
  (`compute.left_to_invest`, used by both Dashboard and Budget). The household
  sums what each person has left, so one person's extra never hides the
  other's gap.
- **Emergency fund target** = budgeted needs + investment over the last
  `EMERGENCY_FUND_MONTHS` (4) months, up to today. Each month uses its own
  year's monthly budget.
- **Opening corpus** is money invested before tracking began. It
  counts toward Invested till date at face value and never touches the budget,
  goal, or catch-up.
- **Health nudges** appear only when something needs a look: no income this
  year, a past year never entered, investing under half the elapsed-year pace, no emergency fund recorded,
  or this year's mix ≥ 15 points off target.

## Code layout

Flat modules at the root:

| Module | Role |
|---|---|
| `config.py` | palette, model constants, labels (the one place for numbers) |
| `models.py` | pydantic schemas for the YAML files |
| `storage.py` | CSV/YAML I/O, validation, atomic saves |
| `audit.py` | the `changes.jsonl` log |
| `compute.py` | the financial model, pure functions |
| `ui.py` | Streamlit helpers: formatting, tiles, theme, save messages |
| `views/` | the four pages |
| `scripts/` | data-folder scaffold, Zerodha importer and summary |
| `tests/` | ₹-exact model tests + headless page renders (`AppTest`) |

## Non-goals

Live prices, broker APIs, market-value tracking, auth, sync, mobile, cloud.
Local only.
