"""The financial model, as pure functions over the loaded data.

Budget is *derived from income*, not entered. The philosophy is fixed; the
split percentages come from config (DEFAULT_BASE_SPLIT / _INCREMENT_SPLIT, with
per-person increment overrides in PROFILE_INCREMENT_SPLITS, or by period in
PROFILE_INCREMENT_SPLIT_PERIODS):

  - In the anchor year (first earning year), total income splits across
    needs / wants / investment per the base split (50/30/20, shared).
  - Every year after, last year's rupee amounts carry forward and only the
    *increment* in income splits per the increment split — so more of each
    raise is invested.

Then, for contributions tracking, the goal is that year's investment amount
split across instruments by the target allocation:

  expected[category] = investment × target%[category]

"actual" comes from contributions.csv; the gap is the shortfall.
"""

from __future__ import annotations

import datetime as dt
from typing import Callable

import pandas as pd

from config import (
    BASELINE_YEAR, CATEGORY_LABELS, DEFAULT_BASE_SPLIT, DEFAULT_INCREMENT_SPLIT,
    EMERGENCY_FUND_MONTHS, INCOME_COMPONENTS,
    PROFILE_BASE_SPLITS, PROFILE_INCREMENT_SPLIT_PERIODS,
    PROFILE_INCREMENT_SPLITS,
    PROJECTION_YEARS_AHEAD,
)
from models import Profile

BUDGET_COLUMNS = [
    "year", "age", "total_income", "yoy", "job_change", "needs", "wants", "investment",
    "monthly_needs", "monthly_wants", "monthly_investment",
    "cumulative_invested", "is_projected",
]


def total_income(row) -> float:
    """Sums a row's income components (salary + bonus + other)."""
    return sum(float(row[c]) for c in INCOME_COMPONENTS)


def annual_income(income: pd.DataFrame) -> pd.DataFrame:
    """Collapses the monthly income rows to one row per (profile, year).

    Income components are summed; ``job_change`` is a per-year flag, so its max
    over the year's rows is kept.
    """
    if income.empty:
        return pd.DataFrame(columns=["profile", "year", *INCOME_COMPONENTS, "job_change"])
    agg = {c: "sum" for c in INCOME_COMPONENTS}
    agg["job_change"] = "max"
    return income.groupby(["profile", "year"], as_index=False).agg(agg)


def increment_split_for(profile_key: str, year: int) -> dict:
    """The split a raise in ``year`` uses: the latest period starting on or
    before ``year`` (the earliest period for years before any), else the
    person's single split, else the default."""
    periods = PROFILE_INCREMENT_SPLIT_PERIODS.get(profile_key)
    if periods:
        started = [y for y in periods if y <= year]
        return periods[max(started) if started else min(periods)]
    return PROFILE_INCREMENT_SPLITS.get(profile_key, DEFAULT_INCREMENT_SPLIT)


def budget_series(profile: Profile, income: pd.DataFrame, today: dt.date | None = None) -> pd.DataFrame:
    """Per-year derived budget for one person: total income split into annual +
    monthly needs/wants/investment via the anchor + increment philosophy, with a
    running cumulative invested.

    Beyond the entered years, projects from the current year to current year + 3:
    income grows by forward_increment_pct and each projected raise splits per the
    person's increment split like any other increment. Projected rows carry
    is_projected=True. A *past* year without income is never projected: a guessed
    goal would show up as a shortfall nobody had (see ``missing_income_years``).

    Zero-income years get no budget row: the anchor is the first *earning* year
    (an all-zero earlier year must not steal the anchor split from the real
    first year), and a mid-series zero year is skipped like a missing one.
    A year earning *less* than the last scales the previous buckets down
    proportionally — the split still sums to the new total and never goes
    negative."""
    yearly = annual_income(income)
    rows = yearly[yearly["profile"] == profile.key].sort_values("year")
    base_split = PROFILE_BASE_SPLITS.get(profile.key, DEFAULT_BASE_SPLIT)

    out = []
    prev_total = None
    prev = {"needs": 0.0, "wants": 0.0, "investment": 0.0}
    cumulative = 0.0

    def add_year(year: int, total: float, projected: bool, job_change: bool) -> None:
        nonlocal prev_total, prev, cumulative
        if prev_total is None:  # anchor year
            amt = {k: total * base_split[k] / 100 for k in base_split}
        elif total < prev_total:  # income drop: shrink all buckets proportionally
            amt = {k: prev[k] * total / prev_total for k in prev}
        else:
            delta = total - prev_total
            split = increment_split_for(profile.key, year)
            amt = {k: prev[k] + delta * split[k] / 100 for k in split}
        cumulative += amt["investment"]
        yoy = (total / prev_total - 1) * 100 if prev_total else None
        out.append(
            {
                "year": year,
                "age": year - profile.birth_year,
                "total_income": round(total),
                "yoy": yoy,
                "job_change": job_change,
                "needs": round(amt["needs"]),
                "wants": round(amt["wants"]),
                "investment": round(amt["investment"]),
                "monthly_needs": round(amt["needs"] / 12),
                "monthly_wants": round(amt["wants"] / 12),
                "monthly_investment": round(amt["investment"] / 12),
                "cumulative_invested": round(cumulative),
                "is_projected": projected,
            }
        )
        prev_total, prev = total, amt

    for _, r in rows.iterrows():
        total = total_income(r)
        if total <= 0:
            continue  # no earnings, no budget row (see docstring)
        add_year(int(r["year"]), total, projected=False,
                 job_change=bool(r.get("job_change", 0)))

    if prev_total is None:  # no earning years at all
        return pd.DataFrame(columns=BUDGET_COLUMNS)

    this_year = (today or dt.date.today()).year
    total = prev_total
    # From the last year that got a row (a current year saved as all zeros was
    # skipped above, and is projected), but never a year that's already past.
    for year in range(max(out[-1]["year"] + 1, this_year), this_year + PROJECTION_YEARS_AHEAD + 1):
        total = total * (1 + profile.forward_increment_pct / 100)
        add_year(year, total, projected=True, job_change=False)

    return pd.DataFrame(out)


def opening_corpus(adjustments: pd.DataFrame, profile_key: str) -> float:
    """Returns a person's opening corpus — money invested before tracking
    began — or ``0.0`` if none is recorded (see ``storage.load_adjustments``)."""
    if adjustments.empty:
        return 0.0
    rows = adjustments[
        (adjustments["profile"] == profile_key) & (adjustments["field"] == "opening_corpus")
    ]
    return float(rows.iloc[0]["value"]) if not rows.empty else 0.0


def split_pct(row) -> dict[str, float]:
    """needs/wants/investment as % of total income, for display."""
    total = row["total_income"]
    if not total:
        return {"needs": 0.0, "wants": 0.0, "investment": 0.0}
    return {k: 100 * row[k] / total for k in ("needs", "wants", "investment")}


def allocation_plan(profile: Profile, targets: pd.DataFrame, years: list[int],
                    categories: list[str]) -> pd.DataFrame:
    """The target allocation in force for each year, one row per year.

    Columns are ``year`` and one % column per category.
    """
    rows = []
    for y in years:
        mix = resolve_target(profile, targets, y)
        rows.append({"year": y, **{c: float(mix.get(c, 0.0)) for c in categories}})
    return pd.DataFrame(rows)


def target_rows_from_plan(profile: Profile, plan: pd.DataFrame, categories: list[str],
                          previous: dict[str, float] | None = None) -> pd.DataFrame:
    """Turns a year-by-year plan back into targets rows, saving a year only
    when its mix differs from the one before it, since a saved year carries
    forward anyway. ``previous`` is the mix in force before the plan's first
    year (default: the person's default target)."""
    rows, previous = [], dict(profile.default_target if previous is None else previous)
    for _, r in plan.sort_values("year").iterrows():
        mix = {c: float(r[c]) for c in categories if float(r[c]) > 0}
        if mix != {c: float(v) for c, v in previous.items() if float(v) > 0}:
            rows += [{"profile": profile.key, "year": int(r["year"]), "category": c, "pct": v}
                     for c, v in mix.items()]
        previous = mix
    return pd.DataFrame(rows, columns=["profile", "year", "category", "pct"])


def resolve_target(profile: Profile, targets: pd.DataFrame, year: int) -> dict[str, float]:
    """Returns the target allocation in force for a person/year.

    Per-year override rows carry forward: the most recent override year ≤ the
    asked year wins. With no override yet, the profile's default_target applies.
    """
    if not targets.empty:
        mine = targets[(targets["profile"] == profile.key) & (targets["year"] <= year)]
        if not mine.empty:
            rows = mine[mine["year"] == mine["year"].max()]
            return dict(zip(rows["category"], rows["pct"]))
    return dict(profile.default_target)


def expected_contributions(
    profile: Profile, income: pd.DataFrame, targets: pd.DataFrame, year: int
) -> dict[str, float]:
    """Returns the planned rupee amount per category for one person/year.

    The whole goal is that year's investment amount, split across instruments by
    the target allocation: ``expected[cat] = investment × target%[cat]``.
    """
    bs = budget_series(profile, income)
    row = bs[bs["year"] == year]
    if row.empty:
        return {}
    investment = row.iloc[0]["investment"]
    target = resolve_target(profile, targets, year)
    return {cat: investment * pct / 100 for cat, pct in target.items()}


def plan_vs_actual(
    profile: Profile, income: pd.DataFrame, targets: pd.DataFrame,
    contributions: pd.DataFrame, year: int,
) -> pd.DataFrame:
    """Expected vs actual contribution per category for one person/year.
    shortfall = actual − expected (negative = under-invested)."""
    expected = expected_contributions(profile, income, targets, year)
    actual_rows = contributions[
        (contributions["profile"] == profile.key) & (contributions["year"] == year)
    ]
    actual = actual_rows.groupby("category")["amount"].sum().to_dict()

    categories = list(expected) + [c for c in actual if c not in expected]
    rows = []
    for cat in categories:
        exp = expected.get(cat, 0.0)
        act = actual.get(cat, 0.0)
        rows.append({"category": cat, "expected": exp, "actual": act, "shortfall": act - exp})
    return pd.DataFrame(rows)


def pct_goal_achieved(pva: pd.DataFrame) -> float:
    """Total actual ÷ total expected, as a percent (the sheet's '%goal achieved')."""
    expected = pva["expected"].sum()
    return 100 * pva["actual"].sum() / expected if expected else 0.0


def available_years(income: pd.DataFrame, contributions: pd.DataFrame,
                    profile: str | None = None) -> list[int]:
    """Sorted years that have income or contribution rows.

    Pass ``profile`` (a profile key) to scope to one person — after per-person
    routing, callers want only the active person's years, not everyone's.
    """
    inc, con = income, contributions
    if profile is not None:
        inc = inc[inc["profile"] == profile]
        con = con[con["profile"] == profile]
    years = pd.concat([inc["year"], con["year"]]).dropna().astype(int)
    return sorted(years.unique().tolist())


def selectable_years(income: pd.DataFrame, contributions: pd.DataFrame,
                     profile: str | None = None, today: dt.date | None = None) -> list[int]:
    """The locked year range every page selector offers: a contiguous span from
    ``BASELINE_YEAR`` (2023, where tracking starts) up to the current year — or the
    latest year that has data, if somehow later. Profile-scoped when a key is
    given. Always non-empty, so a selector never collapses."""
    cur = (today or dt.date.today()).year
    top = max([cur, *available_years(income, contributions, profile)])
    return list(range(BASELINE_YEAR, top + 1))


def emergency_fund_target(profile: Profile, income: pd.DataFrame, year: int | None = None,
                          today: dt.date | None = None) -> float:
    """The emergency-fund *target*: budgeted needs + investment over the last
    ``EMERGENCY_FUND_MONTHS`` months.

    The months end at today's month in the current year, and at December for
    any other ``year`` (default: now). Each month takes its own year's monthly
    budget, so a window reaching back into last year uses last year's budget.
    The *actual* fund held is hand-entered (see ``emergency_fund_actual``).
    Zero when no income has been entered.
    """
    today = today or dt.date.today()
    year = today.year if year is None else year
    budget = budget_series(profile, income, today).set_index("year")
    monthly = budget["monthly_needs"] + budget["monthly_investment"] if not budget.empty else {}
    end = year * 12 + (today.month if year == today.year else 12) - 1
    years = [m // 12 for m in range(end - EMERGENCY_FUND_MONTHS + 1, end + 1)]
    return float(sum(monthly.get(y, 0) for y in years))


def emergency_fund_actual(adjustments: pd.DataFrame, profile_key: str) -> float:
    """Returns the emergency fund a person actually holds (hand-entered), or
    ``0.0`` if none is recorded (see ``storage.load_adjustments``)."""
    if adjustments.empty:
        return 0.0
    rows = adjustments[
        (adjustments["profile"] == profile_key) & (adjustments["field"] == "emergency_fund")
    ]
    return float(rows.iloc[0]["value"]) if not rows.empty else 0.0


def current_salary(income: pd.DataFrame, profile_key: str, year: int) -> float:
    """The last monthly salary entered in ``year``, ``0.0`` if there is none.

    What a new year starts from: a mid-year raise would be diluted by the
    year's average."""
    rows = income[(income["profile"] == profile_key) & (income["year"] == year)
                  & (income["salary"] > 0)]
    return float(rows.sort_values("month").iloc[-1]["salary"]) if not rows.empty else 0.0


def elapsed_year_fraction(today: dt.date | None = None) -> float:
    """Returns how far ``today`` is into its calendar year.

    Args:
        today: The date to measure; defaults to the real today. Pass an
            explicit date for deterministic tests.

    Returns:
        Day-of-year ÷ days-in-year (365 or 366), so mid-year is ≈ 0.5 and
        December 31 is ≈ 1.0.
    """
    today = today or dt.date.today()
    days_in_year = (dt.date(today.year + 1, 1, 1) - dt.date(today.year, 1, 1)).days
    return today.timetuple().tm_yday / days_in_year


def months_left(today: dt.date | None = None) -> int:
    """Months still open this year, counting the current one (October → 3)."""
    return 13 - (today or dt.date.today()).month


def month_span(today: dt.date | None = None) -> str:
    """The months still open this year as text: ``Oct–Dec``, or ``Dec``."""
    today = today or dt.date.today()
    start = dt.date(today.year, today.month, 1).strftime("%b")
    return "Dec" if today.month == 12 else f"{start}–Dec"


def catch_up_amount(profile: Profile, income: pd.DataFrame, targets: pd.DataFrame,
                    contributions: pd.DataFrame, today_year: int) -> float:
    """Lump sum to invest today to erase every *past* year's shortfall.

    Planned minus actual, summed over the years strictly before ``today_year``,
    in plain rupees: no growth (2026-11-02, Rv: a shortfall and returns are
    different things). A surplus in one year nets against a shortfall in
    another. The current year is deliberately excluded — its gap is "still to
    go this year", not catch-up. So is a year whose income was never entered:
    its goal is unknown, so what went in can't be called a surplus either.
    Never below zero, and investing more than this (overshooting the goal) is fine.
    """
    c = contributions[contributions["profile"] == profile.key]
    gap = 0.0
    entered = income.loc[income["profile"] == profile.key, "year"].astype(int).unique()
    for y in entered[entered < today_year]:
        gap += sum(expected_contributions(profile, income, targets, y).values())
        gap -= float(c.loc[c["year"] == y, "amount"].sum())
    return max(0.0, gap)


def left_to_invest(profile: Profile, income: pd.DataFrame, targets: pd.DataFrame,
                   contributions: pd.DataFrame, today_year: int) -> tuple[float, float]:
    """What one person still has to invest to be on plan by December.

    Investing beyond this year's goal pays down the past years' shortfall.

    Returns:
        ``(this_year, past)``: what's left of this year's goal, and what's
        left of the past shortfall after any overshoot this year.
    """
    goal = sum(expected_contributions(profile, income, targets, today_year).values())
    mine = contributions[(contributions["profile"] == profile.key) & (contributions["year"] == today_year)]
    gap = goal - float(mine["amount"].sum())
    past = catch_up_amount(profile, income, targets, contributions, today_year)
    return max(0.0, gap), max(0.0, past + min(0.0, gap))


def missing_income_years(profile: Profile, income: pd.DataFrame, today_year: int) -> list[int]:
    """Years from the first entered one up to ``today_year`` with no income rows.

    Past ones have no goal, so any shortfall in them is unknown, not zero.
    """
    entered = set(income.loc[income["profile"] == profile.key, "year"].astype(int))
    return [y for y in range(min(entered), today_year + 1) if y not in entered] if entered else []


def _default_fmt(value: float) -> str:
    """A plain ₹ formatter with thousands grouping, for callers that don't
    pass their own (see ``health_checks``)."""
    return f"₹{value:,.0f}"


def health_checks(profile: Profile, income: pd.DataFrame, targets: pd.DataFrame,
                  contributions: pd.DataFrame, adjustments: pd.DataFrame,
                  today: dt.date | None = None,
                  fmt: Callable[[float], str] | None = None) -> list[str]:
    """Plain-language data-health nudges for one person; empty when healthy.

    Pure and side-effect free — a view renders whatever comes back (or
    nothing, when the list is empty). Four checks, run independently (any
    number may fire at once):

      1. The current year has no income rows at all, or a past year was skipped.
      2. The current year's investing is badly behind pace: what's gone in
         so far is under half of the elapsed-year share of the goal, and the
         year is at least 3 months in (``elapsed_year_fraction`` ≥ 0.25) —
         too early in January isn't "behind" yet.
      3. No emergency fund has ever been recorded (``emergency_fund_actual``
         is 0).
      4. The current year's contribution mix drifts 15 percentage points or
         more from the current year's target, for any one category — one
         message per drifting category. (Deliberately not cumulative: targets
         are flow targets, and old years judged against a newer target would
         flag intentional target changes as drift.)

    Args:
        fmt: Formats a rupee amount for check #2's message; defaults to a
            plain ``₹12,345`` grouping. Pass ``ui.inr_short`` from a view for
            the app's compact ₹ style — formatting is a UI concern, this stays
            pure.

    Returns:
        Plain-language findings, or ``[]`` when nothing needs attention.
    """
    fmt = fmt or _default_fmt
    today = today or dt.date.today()
    year = today.year
    findings: list[str] = []

    mine_income = income[income["profile"] == profile.key]
    if mine_income[mine_income["year"] == year].empty:
        findings.append(f"No {year} income entered yet.")
    skipped = [y for y in missing_income_years(profile, income, year) if y < year]
    if skipped:
        findings.append(f"No income entered for {', '.join(map(str, skipped))}, so any shortfall "
                        "from then isn't counted.")

    year_goal = sum(expected_contributions(profile, income, targets, year).values())
    if year_goal > 0 and elapsed_year_fraction(today) >= 0.25:
        invested_so_far = float(contributions.loc[
            (contributions["profile"] == profile.key) & (contributions["year"] == year), "amount"
        ].sum())
        expected_by_now = year_goal * elapsed_year_fraction(today)
        if invested_so_far < 0.5 * expected_by_now:
            findings.append(
                f"{year} investing is behind: {fmt(invested_so_far)} in vs "
                f"{fmt(expected_by_now)} expected by now."
            )

    if emergency_fund_actual(adjustments, profile.key) == 0:
        findings.append("Emergency fund not recorded yet. Enter it on Investments to track your buffer.")

    # Drift compares THIS year's flow against THIS year's target — targets are
    # contribution-flow targets, and judging old years against a newer target
    # would flag intentional target changes as drift.
    year_contrib = contributions[
        (contributions["profile"] == profile.key) & (contributions["year"] == year)
    ]
    total_actual = float(year_contrib["amount"].sum())
    if total_actual > 0:
        actual_pct = 100 * year_contrib.groupby("category")["amount"].sum() / total_actual
        target = resolve_target(profile, targets, year)
        for cat in sorted(set(actual_pct.index) | set(target.keys())):
            drift = actual_pct.get(cat, 0.0) - target.get(cat, 0.0)
            if abs(drift) >= 15:
                label = CATEGORY_LABELS.get(cat, cat.replace("_", " ").capitalize())
                findings.append(
                    f"{year}'s mix drifts from its target: {label} is "
                    f"{actual_pct.get(cat, 0.0):.0f}% vs target {target.get(cat, 0.0):.0f}%."
                )

    return findings
