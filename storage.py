"""Read/write the plain-file data store (YAML + CSV).

The data folder is the database: it lives outside the repo (path in .env) and
every loader re-reads from disk — no caching anywhere. The numeric history is
tidy CSVs, keyed by (year, profile) where a year applies:

  income.csv         monthly rows per person — salary + bonus + other
  contributions.csv  what was actually invested, per person/year/category
  targets.csv        per-year target-allocation overrides (optional)
  adjustments.csv    one-off per-person adjustments, e.g. opening_corpus —
                     money invested before tracking began (optional)

The budget (needs/wants/investment) and the emergency-fund target (4 months of
needs + investment) are *derived* from income, not stored. Every save is recorded in the audit log
(see audit.py).
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import yaml

from audit import log_change
from config import INCOME_COMPONENTS
from models import Config, Profile


class AuditLogError(RuntimeError):
    """The CSV was written but its audit record could not be appended.

    Raised after a successful save so callers can tell the user the change is
    on disk yet unaudited, rather than the audit failure passing unnoticed.
    """


REPO_ROOT = Path(__file__).resolve().parent  # this module sits at the repo root

# Income drives everything; the budget split is derived (see compute.py).
# Entered monthly (month 1–12); compute aggregates to yearly. `job_change` is a
# per-year 0/1 flag (repeated across the year's rows) marking a job switch.
# `salary` and `bonus` must be non-negative; `other` is the catch-all (RSU
# vesting, a maturing FD — or a tax payment/clawback) and may go negative.
INCOME_COLUMNS = ["profile", "year", "month", *INCOME_COMPONENTS, "job_change"]
# `notes` is what the row holds, shown in the app; `last_change` says what the
# most recent update was ("+60k SIP in Oct"); `details` is never shown: it keeps
# the questions asked about the row and the answers given, as the record of why
# the number is what it is. Older files without the last two still load.
CONTRIB_COLUMNS = ["year", "profile", "category", "amount", "notes", "last_change", "details"]
OPTIONAL_CONTRIB_COLUMNS = ["last_change", "details"]
TARGETS_COLUMNS = ["profile", "year", "category", "pct"]

# Adjustments are one-off per-person values, not a year-by-year history — a
# key/value row per (profile, field): opening_corpus (money invested before
# tracking began, see compute.opening_corpus) and emergency_fund (the fund
# actually held, vs the derived target — see compute.emergency_fund_actual).
ADJUSTMENTS_COLUMNS = ["profile", "field", "value"]
ALLOWED_ADJUSTMENTS = {"opening_corpus", "emergency_fund"}


YEARS = range(2000, 2101)  # anything else in a CSV is a typo


def data_dir() -> Path:
    """Resolves DATA_DIR from .env at the repo root (parsed by hand to avoid a dependency)."""
    env_file = REPO_ROOT / ".env"
    if not env_file.exists():
        raise FileNotFoundError("missing .env — copy .env.example and set DATA_DIR")
    for line in env_file.read_text().splitlines():
        name, _, raw = line.partition("=")
        raw = raw.strip().strip("\"'")
        if name.strip() == "DATA_DIR" and raw:  # exactly: DATA_DIR_OLD is not it
            path = Path(raw).expanduser()
            if not path.is_dir():
                raise FileNotFoundError(f"DATA_DIR does not exist: {path}")
            return path
    raise KeyError("DATA_DIR not set in .env")


def load_config(root: Path) -> Config:
    with open(root / "config.yaml") as f:
        return Config(**yaml.safe_load(f))


def load_profiles(root: Path, config: Config) -> list[Profile]:
    files = sorted((root / "profiles").glob("*.yaml"))
    if not files:
        raise FileNotFoundError(f"no profile YAMLs found in {root / 'profiles'}")
    profiles = []
    for file in files:
        with open(file) as f:
            profile = Profile(key=file.stem, **yaml.safe_load(f))
        unknown = set(profile.default_target) - set(config.categories)
        if unknown:
            raise ValueError(
                f"{file.name}: default_target uses categories not in config.yaml: {sorted(unknown)}"
            )
        profiles.append(profile)
    return profiles


def load_targets(root: Path, config: Config, profiles: list[Profile]) -> pd.DataFrame:
    path = root / "targets.csv"
    if not path.exists():
        return pd.DataFrame(columns=TARGETS_COLUMNS)
    df = pd.read_csv(path)
    validate_targets(df, config, profiles)
    return df


def validate_targets(df: pd.DataFrame, config: Config, profiles: list[Profile]) -> None:
    _check_columns(df, TARGETS_COLUMNS, "targets.csv")
    if df.empty:
        return
    _check_profiles(df, profiles, "targets.csv")
    _check_required(df, TARGETS_COLUMNS, "targets.csv")
    bad_cat = set(df["category"].dropna()) - set(config.categories)
    if bad_cat:
        raise ValueError(f"targets.csv uses categories not in config.yaml: {sorted(bad_cat)}")
    _check_numeric(df, ["year", "pct"], "targets.csv")
    _check_years(df, "targets.csv")
    if (df["pct"] < 0).any() or (df["pct"] > 100).any():
        raise ValueError("targets.csv has pct outside 0–100")
    _check_no_duplicates(df, ["profile", "year", "category"], "targets.csv")
    for (profile, year), g in df.groupby(["profile", "year"]):
        total = g["pct"].sum()
        if abs(total - 100) > 0.01:
            raise ValueError(f"targets.csv {profile} {int(year)}: pct must sum to 100, got {total}")


def load_adjustments(root: Path, profiles: list[Profile]) -> pd.DataFrame:
    df = _read_optional(root / "adjustments.csv", ADJUSTMENTS_COLUMNS)
    validate_adjustments(df, profiles)
    return df


def validate_adjustments(df: pd.DataFrame, profiles: list[Profile]) -> None:
    _check_columns(df, ADJUSTMENTS_COLUMNS, "adjustments.csv")
    if df.empty:
        return
    _check_profiles(df, profiles, "adjustments.csv")
    bad_field = set(df["field"].dropna()) - ALLOWED_ADJUSTMENTS
    if bad_field:
        raise ValueError(f"adjustments.csv has unknown fields: {sorted(bad_field)}")
    _check_required(df, ADJUSTMENTS_COLUMNS, "adjustments.csv")
    _check_numeric(df, ["value"], "adjustments.csv")
    _check_non_negative(df, ["value"], "adjustments.csv")
    _check_no_duplicates(df, ["profile", "field"], "adjustments.csv")


def load_income(root: Path, profiles: list[Profile]) -> pd.DataFrame:
    df = _read_optional(root / "income.csv", INCOME_COLUMNS)
    if "job_change" not in df.columns:  # tolerate older files without the flag
        df["job_change"] = 0
    df["job_change"] = df["job_change"].fillna(0)  # a blank cell means no
    validate_income(df, profiles)
    return df.sort_values(["profile", "year"]).reset_index(drop=True)


def validate_income(df: pd.DataFrame, profiles: list[Profile]) -> None:
    _check_columns(df, INCOME_COLUMNS, "income.csv")
    _check_profiles(df, profiles, "income.csv")
    if df.empty:
        return
    _check_numeric(df, ["year", "month", *INCOME_COMPONENTS, "job_change"], "income.csv")
    _check_required(df, ["profile", "year", "month", *INCOME_COMPONENTS, "job_change"], "income.csv")
    _check_years(df, "income.csv")
    if not df["month"].isin(range(1, 13)).all():
        raise ValueError("income.csv has rows with a month that isn't 1–12")
    if not df["job_change"].isin([0, 1]).all():
        raise ValueError("income.csv has rows with a job_change that isn't 0 or 1")
    # `other` is the catch-all (RSU vesting, a maturing FD — or a tax payment
    # / clawback) and is allowed to go negative; salary and bonus are not.
    _check_non_negative(df, [c for c in INCOME_COMPONENTS if c != "other"], "income.csv")
    _check_no_duplicates(df, ["profile", "year", "month"], "income.csv")


def load_contributions(root: Path, config: Config, profiles: list[Profile]) -> pd.DataFrame:
    df = _read_optional(root / "contributions.csv", CONTRIB_COLUMNS)
    for col in OPTIONAL_CONTRIB_COLUMNS:
        if col not in df.columns:
            df[col] = None
    validate_contributions(df, config, profiles)
    return df


def validate_contributions(df: pd.DataFrame, config: Config, profiles: list[Profile]) -> None:
    _check_columns(df, [c for c in CONTRIB_COLUMNS if c not in OPTIONAL_CONTRIB_COLUMNS],
                   "contributions.csv")
    _check_profiles(df, profiles, "contributions.csv")
    if df.empty:
        return
    _check_numeric(df, ["year", "amount"], "contributions.csv")
    _check_required(df, ["year", "profile", "category", "amount"], "contributions.csv")
    _check_years(df, "contributions.csv")
    bad = set(df["category"].dropna()) - set(config.categories)
    if bad:
        raise ValueError(f"contributions.csv uses categories not in config.yaml: {sorted(bad)}")
    _check_non_negative(df, ["amount"], "contributions.csv")
    _check_no_duplicates(df, ["profile", "year", "category"], "contributions.csv")


def _save(root: Path, filename: str, df: pd.DataFrame, sort_cols: list[str],
          columns: list[str]) -> None:
    """Writes a history CSV and appends an audit record of what changed.

    The on-disk file is read both before and after the write, so the audit
    comparison is between two CSV-normalised frames (no spurious int-vs-float
    diffs).

    The CSV is replaced atomically. If the audit record can't be appended the
    data is already safely saved, so this raises ``AuditLogError`` *after* the
    write — callers surface it as "saved, but not audited" rather than losing
    the change.

    Args:
        root: Data folder to write into.
        filename: Target CSV name.
        df: Full replacement contents.
        sort_cols: Column order to sort rows by before writing.
        columns: Canonical column list for the audit comparison.
    """
    path = root / filename
    before = _read_optional(path, columns)
    # Write to a sibling temp file and swap it in: os.replace is atomic on the
    # same filesystem, so an interrupted write can never leave a half-written
    # CSV where the real data used to be.
    tmp = path.with_name(f".{filename}.tmp")
    try:
        df.sort_values(sort_cols).to_csv(tmp, index=False)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    after = _read_optional(path, columns)
    failure = log_change(root, filename, before, after, columns)
    if failure:
        raise AuditLogError(failure)


def save_income(root: Path, df: pd.DataFrame) -> None:
    _save(root, "income.csv", df, ["profile", "year", "month"], INCOME_COLUMNS)


def save_contributions(root: Path, df: pd.DataFrame) -> None:
    _save(root, "contributions.csv", df, ["year", "profile", "category"], CONTRIB_COLUMNS)


def save_targets(root: Path, df: pd.DataFrame) -> None:
    _save(root, "targets.csv", df, ["profile", "year", "category"], TARGETS_COLUMNS)


def save_adjustments(root: Path, df: pd.DataFrame) -> None:
    _save(root, "adjustments.csv", df, ["profile", "field"], ADJUSTMENTS_COLUMNS)


def _read_optional(path: Path, columns: list[str]) -> pd.DataFrame:
    """Reads a CSV, or returns an empty frame with ``columns`` if it's absent.

    A fresh data folder only needs ``config.yaml`` + ``profiles/``; the history
    CSVs are created on first save, so a missing one means "nothing entered yet".
    """
    if not path.exists():
        return pd.DataFrame(columns=columns)
    return pd.read_csv(path)


def _check_columns(df: pd.DataFrame, expected: list[str], filename: str) -> None:
    missing = [c for c in expected if c not in df.columns]
    if missing:
        raise ValueError(f"{filename} is missing columns: {missing}")


def _check_profiles(df: pd.DataFrame, profiles: list[Profile], filename: str) -> None:
    bad = set(df["profile"].dropna()) - {p.key for p in profiles}
    if bad:
        raise ValueError(f"{filename} has unknown profiles: {sorted(bad)}")


def _check_required(df: pd.DataFrame, columns: list[str], filename: str) -> None:
    """Rejects rows with a blank cell in any of ``columns``.

    An editor row added with only some cells filled (say, an amount but no
    category) would otherwise save, and a blank category then drops out of
    every per-category view while still counting in the totals.
    """
    blank = [c for c in columns if df[c].isna().any()]
    if blank:
        raise ValueError(f"{filename} has rows with a missing {', '.join(blank)}")


def _check_numeric(df: pd.DataFrame, columns: list[str], filename: str) -> None:
    """Rejects hand-edited cells that aren't numbers (e.g. ``amount = "abc"``).

    A value that won't coerce becomes NaN; flag any column where coercion turns a
    present value into NaN, so a typo fails loudly instead of silently passing the
    non-negative check.
    """
    for col in columns:
        coerced = pd.to_numeric(df[col], errors="coerce")
        if (coerced.isna() & df[col].notna()).any():
            raise ValueError(f"{filename} has non-numeric values in {col}")


def _check_years(df: pd.DataFrame, filename: str) -> None:
    """Rejects a mistyped year (2206, 2026.5), which would otherwise load fine
    and leave the real year without its row."""
    bad = sorted(set(df["year"]) - set(YEARS))
    if bad:
        raise ValueError(f"{filename} has a year that looks wrong: {', '.join(f'{y:g}' for y in bad[:3])}")


def _check_non_negative(df: pd.DataFrame, columns: list[str], filename: str) -> None:
    for col in columns:
        if (pd.to_numeric(df[col], errors="coerce") < 0).any():
            raise ValueError(f"{filename} has negative values in {col}")


def _check_no_duplicates(df: pd.DataFrame, keys: list[str], filename: str) -> None:
    dups = df[df.duplicated(keys, keep=False)]
    if not dups.empty:
        sample = dups[keys].drop_duplicates().head(3).to_dict("records")
        raise ValueError(f"{filename} has duplicate rows for {keys}: {sample}")
