import pandas as pd, pytest, storage


def test_save_raises_when_the_audit_record_cannot_be_written(tmp_path, monkeypatch):
    """Codex 2026-07-21: audit failures were swallowed, so a save could land
    on disk with no trail and the user would never know."""
    monkeypatch.setattr(storage, "log_change", lambda *a, **k: "OSError: disk full")
    df = pd.DataFrame([{"profile": "rv", "year": 2026, "month": 1, "salary": 100,
                        "bonus": 0, "other": 0, "job_change": 0}])
    with pytest.raises(storage.AuditLogError):
        storage.save_income(tmp_path, df)
    # The data must still be safely written — the audit is the only casualty.
    assert (tmp_path / "income.csv").exists()
    assert len(pd.read_csv(tmp_path / "income.csv")) == 1


def test_write_is_atomic_and_leaves_no_temp_file(tmp_path):
    df = pd.DataFrame([{"profile": "rv", "year": 2026, "month": 1, "salary": 100,
                        "bonus": 0, "other": 0, "job_change": 0}])
    storage.save_income(tmp_path, df)
    assert not list(tmp_path.glob(".*.tmp"))


# YAML guardrails (Codex 2026-07-21): a financial model shouldn't accept an
# allocation that only balances on paper, or a config that breaks every rate.

import pytest as _pytest
from pydantic import ValidationError

import models


def _profile(**over):
    base = dict(key="rv", name="Rv", birth_year=1998, forward_increment_pct=10,
                default_target={"mfs": 60, "gold_metals": 40})
    return models.Profile(**{**base, **over})


def test_allocation_rejects_negative_weights_even_when_it_sums_to_100():
    with _pytest.raises(ValidationError, match="negative"):
        _profile(default_target={"mfs": 120, "gold_metals": -20})


def test_allocation_rejects_empty_target():
    with _pytest.raises(ValidationError, match="at least one"):
        _profile(default_target={})


def test_config_rejects_empty_or_duplicated_categories():
    with _pytest.raises(ValidationError, match="empty"):
        models.Config(categories=[])
    with _pytest.raises(ValidationError, match="duplicates"):
        models.Config(categories=["mfs", "mfs"])


# Stale-tab guard helpers (Codex #7): fingerprint a slice, detect an on-disk
# change since an editor opened.

import ui


def test_slice_sig_is_order_independent_and_ignores_float_noise():
    a = pd.DataFrame({"category": ["mfs", "gold_metals"], "amount": [100.0, 200.0]})
    b = pd.DataFrame({"category": ["gold_metals", "mfs"], "amount": [200, 100]})  # reordered, ints
    assert ui.slice_sig(a, ["category", "amount"]) == ui.slice_sig(b, ["category", "amount"])


def test_slice_sig_distinguishes_a_real_change():
    a = pd.DataFrame({"category": ["mfs"], "amount": [100.0]})
    b = pd.DataFrame({"category": ["mfs"], "amount": [101.0]})
    assert ui.slice_sig(a, ["category", "amount"]) != ui.slice_sig(b, ["category", "amount"])


def test_stale_since_open_true_when_disk_moved(monkeypatch):
    ss = {"seed": ("x",)}
    monkeypatch.setattr(ui.st, "session_state", ss)
    monkeypatch.setattr(ui.st, "warning", lambda *a, **k: None)
    monkeypatch.setattr(ui.st, "rerun", lambda: None)
    assert ui.stale_since_open("seed", ("y",), "test") is True


def test_stale_since_open_false_when_unchanged(monkeypatch):
    ss = {"seed": ("x",)}
    monkeypatch.setattr(ui.st, "session_state", ss)
    assert ui.stale_since_open("seed", ("x",), "test") is False


def test_last_entry_is_per_person_and_counts_adjustments(tmp_path):
    """Adjustment saves have no year, so ``touched`` is empty; the person
    still has to be found from the logged rows."""
    import datetime as dt
    import json

    import audit
    import ui

    log = [
        {"ts": "2026-10-01T10:00:00+05:30", "file": "income.csv", "touched": [["rv", 2026]],
         "added": [], "removed": []},
        {"ts": "2026-10-20T10:00:00+05:30", "file": "adjustments.csv", "touched": [],
         "added": [{"profile": "cheeni", "field": "emergency_fund", "value": 1}], "removed": []},
    ]
    (tmp_path / "changes.jsonl").write_text("\n".join(json.dumps(r) for r in log) + "\n")
    assert audit.last_entry(tmp_path, "rv")[1] == "income.csv"
    assert audit.last_entry(tmp_path, "cheeni")[1] == "adjustments.csv"
    assert audit.last_entry(tmp_path, "nobody") is None
    assert ui.last_entry_text(tmp_path, ["cheeni"], today=dt.date(2026, 10, 23)) == (
        "Last entry 20 Oct 2026 (Investments), 3 days ago")
    assert ui.last_entry_text(tmp_path, ["rv", "cheeni"], today=dt.date(2026, 10, 23)).startswith(
        "Last entry 20 Oct")  # household: the newest of anyone's
    assert ui.last_entry_text(tmp_path / "missing", ["rv"]) == ""


def test_row_last_changed_keeps_the_latest_save_per_row(tmp_path):
    import json

    import audit

    log = [
        {"ts": "2026-07-01T10:00:00+05:30", "file": "contributions.csv",
         "added": [{"profile": "rv", "year": 2026, "category": "mfs", "amount": 1}]},
        {"ts": "2026-10-27T10:00:00+05:30", "file": "contributions.csv",
         "added": [{"profile": "rv", "year": 2026, "category": "mfs", "amount": 2}]},
        {"ts": "2026-10-28T10:00:00+05:30", "file": "income.csv",
         "added": [{"profile": "rv", "year": 2026, "category": "mfs"}]},
        {"ts": "2026-10-29T10:00:00+05:30", "file": "contributions.csv", "added": 500},
    ]
    (tmp_path / "changes.jsonl").write_text("\n".join(json.dumps(r) for r in log) + "\n")
    stamps = audit.row_last_changed(tmp_path, "contributions.csv", ["profile", "year", "category"])
    assert list(stamps) == [("rv", 2026, "mfs")]
    assert stamps[("rv", 2026, "mfs")].day == 27


def test_row_last_changed_ignores_text_only_edits(tmp_path):
    import json

    import audit

    key = {"profile": "rv", "year": 2026, "category": "mfs"}
    log = [
        {"ts": "2026-07-01T10:00:00+05:30", "file": "contributions.csv",
         "added": [{**key, "amount": 5, "notes": None}], "removed": []},
        {"ts": "2026-10-27T10:00:00+05:30", "file": "contributions.csv",
         "added": [{**key, "amount": 5, "notes": "SIP"}], "removed": [{**key, "amount": 5, "notes": None}]},
    ]
    (tmp_path / "changes.jsonl").write_text("\n".join(json.dumps(r) for r in log) + "\n")
    stamps = audit.row_last_changed(tmp_path, "contributions.csv", ["profile", "year", "category"])
    assert stamps[("rv", 2026, "mfs")].month == 7


# Hand-edited files: typos are refused, and .env is read exactly.

@pytest.mark.parametrize("year", [2206, 2026.5, 26])
def test_mistyped_year_is_refused_everywhere(year):
    profile = models.Profile(key="rv", name="Rv", birth_year=1998, forward_increment_pct=5,
                             default_target={"mfs": 100})
    config = models.Config(categories=["mfs"])
    income = pd.DataFrame([{"profile": "rv", "year": year, "month": 1, "salary": 1, "bonus": 0,
                            "other": 0, "job_change": 0}])
    row = pd.DataFrame([{"profile": "rv", "year": year, "category": "mfs", "amount": 1, "notes": "", "pct": 100}])
    with pytest.raises(ValueError, match="year that looks wrong"):
        storage.validate_income(income, [profile])
    with pytest.raises(ValueError, match="year that looks wrong"):
        storage.validate_contributions(row, config, [profile])
    with pytest.raises(ValueError, match="year that looks wrong"):
        storage.validate_targets(row, config, [profile])


@pytest.mark.parametrize("column, value", [("month", 1.5), ("month", 13), ("job_change", 2)])
def test_income_refuses_a_bad_month_or_job_change(column, value):
    profile = models.Profile(key="rv", name="Rv", birth_year=1998, forward_increment_pct=5,
                             default_target={"mfs": 100})
    row = {"profile": "rv", "year": 2026, "month": 1, "salary": 1, "bonus": 0, "other": 0, "job_change": 0}
    with pytest.raises(ValueError, match=column):
        storage.validate_income(pd.DataFrame([{**row, column: value}]), [profile])


def test_env_uses_exactly_data_dir(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir(), new.mkdir()
    monkeypatch.setattr(storage, "REPO_ROOT", tmp_path)
    (tmp_path / ".env").write_text(f'DATA_DIR_OLD={old}\n# DATA_DIR={old}\nDATA_DIR = "{new}"\n')
    assert storage.data_dir() == new
    (tmp_path / ".env").write_text("DATA_DIR=\n")
    with pytest.raises(KeyError, match="not set"):
        storage.data_dir()
