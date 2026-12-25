# How this tracker works: a 5-minute guide

For anyone using the app for the first time (hi, Cheeni 👋). No finance or code
background needed. The technical details live in the [README](../README.md).

## The one idea

The app answers one question: **did we invest what the plan said this year?**
It doesn't track what your investments are *worth*: no live prices, no market
values. The plan said put in ₹X, you put in ₹Y.

Everything starts from your income:

```
Income  →  Budget  →  Allocation  →  Investments
(you type) (derived) (you set %s)   (you record)
```

- **Income** is the only money fact you enter. Everything else is computed
  from it or compared against it.
- **Budget** splits that income into needs / wants / investment. Your first
  earning year uses the base split. After that, only each year's *raise* is
  split, and that split leans toward investing, so the more you earn, the
  bigger the share you invest. The Budget page shows your exact percentages
  (they live in `config.py`). You never type a budget; changing income
  changes it.
- **Allocation** is how the investment slice spreads across instruments
  (mutual funds 45%, gold 25%, …). Percentages must sum to 100. A year's
  allocation carries forward until you set a newer one. It sits on the
  **Budget** page, under the monthly split, so you can see what each
  instrument takes out of the monthly goal.
- **Investments** is where you record what you invested. Do it whenever money
  goes in: open it, pick the year, add or update a row, Save. The plan sits
  next to it.

## Your page, your colours

The app shows **one person at a time**. Open it with your own link and keep it
bookmarked:

- `http://localhost:8501/?profile=rv`
- `http://localhost:8501/?profile=cheeni`
- `http://localhost:8501/?profile=household` (both of you, read-only)

There's no switch button and no name on the page. The **accent colours** tell
you whose page it is: platinum grays for rv, pink and raspberry for cheeni,
teal for the household. The choice sticks as you move between pages.

Under every page title, a small line says when data was last entered and on
which page, so you can tell at a glance whether Investments are up to date.

## Reading the Dashboard

Top to bottom:

1. **To be on plan by December:** what's left of this year's goal plus any
   shortfall from past years, and what that comes to per remaining month.
   Investing *more* than this year's goal pays down the past shortfall, and
   going past both is always fine.
2. **Three lifetime tiles:** earned to date, invested to date, and the year's
   **total goal** (this year's plan plus any shortfall carried over from past
   years).
3. **The journey, year on year:** bars show total income and the planned
   goal side by side, and a line shows what you actually invested. Until you
   enter this year's income, its bars are an estimate from last year's, and
   a note under the chart says so.
4. **Your mix vs the plan:** each instrument's share of everything you've
   invested, beside its share of what the plan asked for over the same years.
5. **Health:** short nudges that appear only when something needs a look: no
   income entered yet this year, a past year whose income was never entered,
   investing badly behind pace, no emergency fund recorded, or this year's mix
   drifting from target.

Your **opening corpus**, the money you'd already invested before you started
tracking, is set once at the bottom of Investments. It counts toward
"Invested till date" at face value and stays out of the budget, the goal,
catch-up and plan-vs-actual.

On the household page, the tiles and charts add both of you together. What's
left to invest is worked out per person and then added up, so one person's
extra never hides the other's gap. Health nudges stay on each person's own
page.

Everywhere in the app, the **primary accent means "what actually happened"**
and the **secondary accent means "what was planned"**.

## What to do, and when

- **Monthly (2 minutes):** nothing is required, but recording contributions on
  **Investments** as you invest beats reconstructing them in December.
- **When salary changes** (raise, bonus, job switch): update that year on
  **Income**. Tick "Job change this year?" if you switched jobs. A tax payment
  or clawback goes under *other*, the one field allowed to go negative.
- **Once a year:** check the target allocation on **Budget** still matches
  where you want money to go.
- **Zerodha for equities/MFs?** `scripts/zerodha_summary.py` shows what went in
  from any tradebook export, and `scripts/import_tradebook.py` turns a year of
  it into contribution rows, one per category: gold and silver funds and ETFs
  under Gold, liquid and debt ones under arbitrage / debt. The README has the
  commands.

## Things that surprise people

- **The emergency-fund *target* is automatic:** your budgeted needs plus
  investment for the last 4 months (`EMERGENCY_FUND_MONTHS`), so it grows with
  your pay. What you *actually* hold is entered by hand on Investments.
- **Saving is safe.** Every save is checked first (sums, duplicates, blanks,
  negative numbers except income's *other*) and refused with a message if
  something's off. Every change is also appended to an audit log
  (`changes.jsonl`).
- **Two tabs are fine.** If the data changed since a page opened, the page picks
  up the new numbers. If you were in the middle of an edit, it says so and asks
  you to redo it, so nothing newer is overwritten.
- **A year you earned nothing** has no budget and no goal, so it doesn't
  distort other years. The same goes for a past year you never entered, and
  the Dashboard tells you about that one.
- **Catch-up is past years' shortfall** in plain rupees, with no growth added.
  The "To be on plan" banner adds this year's remaining goal to it. On the
  journey chart, the current year's goal bar covers only the part of the year
  that has passed.
- The ₹ figures use Indian grouping and short forms: `₹55.8L` is 55.8 lakh,
  `₹3.40Cr` is 3.40 crore.
