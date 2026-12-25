"""Render every page headlessly against a throwaway data folder."""

import base64
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

import storage

REPO_ROOT = Path(__file__).resolve().parent.parent

PAGES = [
    "views/dashboard.py",
    "views/income.py",
    "views/budget_projection.py",
    "views/investments.py",
]

TARGET = (
    "default_target: {mfs: 45, gold_metals: 25, indian_stocks: 5, us_market: 10, ppf: 5, fixed_deposit: 10}\n"
)


@pytest.fixture
def fake_data_dir(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text(
        "categories: [us_market, indian_stocks, mfs, fixed_deposit, epf, ppf, nps, gold_metals]\n"
    )
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "rv.yaml").write_text(
        "name: Rv\nbirth_year: 1998\nforward_increment_pct: 10\n" + TARGET
    )
    (profiles / "cheeni.yaml").write_text(
        "name: Cheeni\nbirth_year: 1998\nforward_increment_pct: 10\n" + TARGET
    )
    (tmp_path / "income.csv").write_text(
        "profile,year,month,salary,bonus,other,job_change\n"
        "rv,2023,1,1107389,0,0,0\n"
        "rv,2024,1,1425283,0,0,0\n"
        "rv,2025,1,3571045,0,0,1\n"
    )
    (tmp_path / "contributions.csv").write_text(
        "year,profile,category,amount,notes\n"
        "2024,rv,us_market,39345.5,\n"
        "2024,rv,mfs,169766,\n"
    )
    monkeypatch.setattr(storage, "data_dir", lambda: tmp_path)
    return tmp_path


@pytest.fixture
def fresh_data_dir(tmp_path, monkeypatch):
    """A brand-new folder: only config.yaml + profiles/, no history CSVs yet."""
    (tmp_path / "config.yaml").write_text(
        "categories: [us_market, indian_stocks, mfs, fixed_deposit, epf, ppf, nps, gold_metals]\n"
    )
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "rv.yaml").write_text(
        "name: Rv\nbirth_year: 1998\nforward_increment_pct: 10\n" + TARGET
    )
    monkeypatch.setattr(storage, "data_dir", lambda: tmp_path)
    return tmp_path


@pytest.mark.parametrize("page", PAGES)
@pytest.mark.parametrize("profile", ["rv", "cheeni"])
def test_page_renders_without_errors(page, profile, fake_data_dir):
    """Render every page for BOTH profiles — the default profile is the one
    without data in this fixture, so rendering only it would skip every chart
    branch (this blind spot once hid an undefined-name crash)."""
    at = AppTest.from_file(str(REPO_ROOT / page), default_timeout=20)
    at.query_params["profile"] = profile
    at.run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]


def test_household_dashboard_renders(fake_data_dir):
    at = AppTest.from_file(str(REPO_ROOT / "views/dashboard.py"), default_timeout=20)
    at.query_params["profile"] = "household"
    at.run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]


def test_household_dashboard_sums_both_people(fake_data_dir):
    """The fixture's contributions are all rv's, so household 'Invested' must
    equal rv's (cheeni adds nothing), not fall back to one default person."""
    (fake_data_dir / "contributions.csv").write_text(
        "year,profile,category,amount,notes\n2024,rv,mfs,100000,\n2024,cheeni,mfs,50000,\n")

    def invested(profile):
        at = AppTest.from_file(str(REPO_ROOT / "views/dashboard.py"), default_timeout=20)
        at.query_params["profile"] = profile
        at.run()
        tile = next(m.value for m in at.markdown if "Invested till date" in m.value)
        return tile.split("class='val'")[1].split(">")[1].split("<")[0]

    assert invested("rv") == "₹1.0L"
    assert invested("household") == "₹1.5L"


def test_household_falls_back_on_per_person_pages(fake_data_dir):
    at = AppTest.from_file(str(REPO_ROOT / "views/income.py"), default_timeout=20)
    at.query_params["profile"] = "household"
    at.run()
    assert not at.exception, at.exception
    assert at.query_params["profile"] != ["household"]


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_on_fresh_data_dir(page, fresh_data_dir):
    """README promises config.yaml + profiles/ is enough to start — no CSVs."""
    at = AppTest.from_file(str(REPO_ROOT / page), default_timeout=20).run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]


def test_income_noop_save_warns_instead_of_confirming(fake_data_dir):
    """Saving without a real change must say so, not flash a misleading 'Saved.'
    — this is the cell-didn't-commit symptom that looked like a lost edit. The
    first save fills the 12 months; a second, unchanged save is the no-op."""
    at = AppTest.from_file(str(REPO_ROOT / "views/income.py"), default_timeout=20)
    at.query_params["profile"] = "rv"
    at.run()
    at.selectbox[0].set_value(2023).run()  # rv 2023 has one seeded month
    at.button(key="inc_rv_2023_save").click().run()   # writes all 12 months
    at.button(key="inc_rv_2023_save").click().run()   # nothing changed now
    assert not at.exception, at.exception
    assert "No changes to save" in " ".join(m.value for m in at.warning)
    assert "Saved" not in " ".join(s.value for s in at.success)


def test_flash_shows_on_the_next_run_then_clears(fake_data_dir):
    """Saves queue their confirmation (ui.flash) instead of calling st.success
    right before st.rerun, which the browser wipes. page_header shows a queued
    message once. (AppTest keeps stale elements a browser clears, so the old
    bug itself can't be reproduced here — this pins the mechanism instead.)"""
    at = AppTest.from_file(str(REPO_ROOT / "views/investments.py"), default_timeout=20)
    at.query_params["profile"] = "rv"
    at.session_state["_flash"] = ("success", "Saved.")
    at.run()
    assert "Saved." in " ".join(s.value for s in at.success)
    assert "_flash" not in at.session_state


def test_save_queues_its_confirmation(fake_data_dir):
    at = AppTest.from_file(str(REPO_ROOT / "views/investments.py"), default_timeout=20)
    at.query_params["profile"] = "rv"
    at.run()
    at.number_input(key="ef_rv").set_value(150_000)
    at.button(key="save_ef_rv").click().run()
    assert not at.exception, at.exception
    assert "Saved." in " ".join(s.value for s in at.success)
    assert "emergency_fund,150000" in (fake_data_dir / "adjustments.csv").read_text()


def test_audit_failure_reads_as_saved_but_unaudited(fake_data_dir, monkeypatch):
    """The CSV is written before the audit record; if only the audit fails the
    page must not claim 'Not saved'."""
    monkeypatch.setattr(storage, "log_change", lambda *a, **k: "OSError: disk full")
    at = AppTest.from_file(str(REPO_ROOT / "views/investments.py"), default_timeout=20)
    at.query_params["profile"] = "rv"
    at.run()
    at.number_input(key="ef_rv").set_value(150_000)
    at.button(key="save_ef_rv").click().run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    assert "Saved, but the audit log" in " ".join(w.value for w in at.warning)
    assert "emergency_fund" in (fake_data_dir / "adjustments.csv").read_text()


def test_investments_save_keeps_hidden_details(fake_data_dir):
    """`details` isn't shown in the table, so a save must carry it through.
    The file starts without `last_change`; finding that header afterwards
    proves the save really rewrote it."""
    (fake_data_dir / "contributions.csv").write_text(
        "year,profile,category,amount,notes,details\n"
        "2024,rv,mfs,169766,,Q: which funds? A: PPFAS\n")
    at = AppTest.from_file(str(REPO_ROOT / "views/investments.py"), default_timeout=20)
    at.query_params["profile"] = "rv"
    at.run()
    at.selectbox[0].set_value(2024).run()
    at.button(key="save_contrib_rv_2024").click().run()
    assert not at.exception, at.exception
    saved_csv = (fake_data_dir / "contributions.csv").read_text()
    assert "last_change" in saved_csv.splitlines()[0]
    assert "Q: which funds? A: PPFAS" in saved_csv


@pytest.mark.parametrize("page", ["views/income.py", "views/budget_projection.py",
                                  "views/investments.py"])
@pytest.mark.parametrize("profile", ["rv", "household"])
def test_switching_profile_on_any_page_finds_a_page(page, profile, fake_data_dir):
    """Editing ?profile= while on any page must never hit 'Page not found':
    every page is registered for every profile, only hidden from the nav."""
    at = AppTest.from_file(str(REPO_ROOT / "app.py"), default_timeout=20)
    at.query_params["profile"] = profile
    at.run()
    at.switch_page(page).run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]


def test_new_income_year_prefills_the_latest_salary_and_says_it_is_unsaved(fake_data_dir):
    """2024 has rows for 2023 only: the grid carries the last salary, and nothing
    claims the months are entered before a save."""
    (fake_data_dir / "income.csv").write_text(
        "profile,year,month,salary,bonus,other,job_change\nrv,2023,1,100000,0,0,0\nrv,2023,12,150000,90000,0,0\n")
    at = AppTest.from_file(str(REPO_ROOT / "views/income.py"), default_timeout=20)
    at.query_params["profile"] = "rv"
    at.run()
    at.selectbox[0].set_value(2024).run()
    text = " ".join(m.value for m in at.markdown)
    assert not at.exception, at.exception
    assert "isn't saved yet" in text and "of 12 months entered" not in text
    assert set(at.session_state["inc_rv_2024_grid"]["salary"]) == {150000}


def test_last_entry_names_a_page_that_exists():
    import ui
    assert set(ui.FILE_PAGES.values()) <= {"Income", "Budget", "Investments"}


THIS_YEAR = dt.date.today().year


def dashboard(profile):
    at = AppTest.from_file(str(REPO_ROOT / "views/dashboard.py"), default_timeout=20)
    at.query_params["profile"] = profile
    at.run()
    assert not at.exception, at.exception
    return at


def text_of(at):
    return " ".join([m.value for m in at.markdown] + [c.value for c in at.caption])


def journey(at):
    """The journey chart's traces as {name: {year: value}}."""
    def values(y):  # plotly packs numeric arrays as base64
        return np.frombuffer(base64.b64decode(y["bdata"]), y["dtype"]) if isinstance(y, dict) else y
    spec = json.loads(at.get("plotly_chart")[0].proto.spec)
    return {t["name"]: dict(zip(t["x"], values(t["y"]))) for t in spec["data"]}


def write_years(folder, income, contributions):
    (folder / "income.csv").write_text("profile,year,month,salary,bonus,other,job_change\n" + "".join(
        f"{p},{y},1,{s},0,0,0\n" for p, y, s in income))
    (folder / "contributions.csv").write_text("year,profile,category,amount,notes\n" + "".join(
        f"{y},{p},mfs,{a},\n" for p, y, a in contributions))


def test_household_is_not_on_plan_while_one_person_is_behind(fake_data_dir):
    """rv's extra 2L must not cancel cheeni's 2L gap."""
    write_years(fake_data_dir, [("rv", THIS_YEAR, 1_000_000), ("cheeni", THIS_YEAR, 1_000_000)],
                [("rv", THIS_YEAR, 400_000)])
    assert "You're on plan" in text_of(dashboard("rv"))
    household = text_of(dashboard("household"))
    assert "You're on plan" not in household
    assert f"₹2.0L left of {THIS_YEAR}'s goal" in household


def test_budget_and_dashboard_clear_a_shortfall_once_it_is_paid(fake_data_dir):
    write_years(fake_data_dir, [("rv", THIS_YEAR - 1, 1_000_000), ("rv", THIS_YEAR, 1_000_000)],
                [("rv", THIS_YEAR, 400_000)])
    assert "You're on plan" in text_of(dashboard("rv"))
    at = AppTest.from_file(str(REPO_ROOT / "views/budget_projection.py"), default_timeout=20)
    at.query_params["profile"] = "rv"
    at.run()
    assert f"to finish {THIS_YEAR}: ₹0" in text_of(at)


def test_journey_shows_this_year_before_its_income_is_entered(fake_data_dir):
    write_years(fake_data_dir, [("rv", THIS_YEAR - 1, 1_000_000), ("cheeni", THIS_YEAR - 1, 1_000_000),
                                ("rv", THIS_YEAR, 1_000_000)],
                [("cheeni", THIS_YEAR, 50_000)])
    cheeni, both = dashboard("cheeni"), dashboard("household")
    year = str(THIS_YEAR)
    assert journey(cheeni)["Invested"][year] == 50_000
    assert journey(cheeni)["Income"][year] == pytest.approx(1_100_000)  # last year's + 10%
    assert journey(both)["Income"][year] == pytest.approx(2_100_000)
    assert "income isn't entered yet" in text_of(cheeni)
    assert "income isn't entered for both of you yet" in text_of(both)
    assert "income isn't entered" not in text_of(dashboard("rv"))


# Data that changes on disk while a page is open.

def page(path, profile="rv"):
    at = AppTest.from_file(str(REPO_ROOT / path), default_timeout=20)
    at.query_params["profile"] = profile
    at.run()
    assert not at.exception, at.exception
    return at


def warnings_of(at):
    return " ".join(w.value for w in at.warning)


def test_an_old_tab_cannot_overwrite_a_newer_emergency_fund(fake_data_dir):
    path = fake_data_dir / "adjustments.csv"
    path.write_text("profile,field,value\nrv,emergency_fund,100000\n")
    old, untouched = page("views/investments.py"), page("views/investments.py")
    old.number_input(key="ef_rv").set_value(150_000).run()
    path.write_text("profile,field,value\nrv,emergency_fund,300000\n")  # another tab saves
    old.button(key="save_ef_rv").click().run()
    assert "changed on disk" in warnings_of(old)
    assert "300000" in path.read_text()
    assert old.number_input(key="ef_rv").value == 300_000
    untouched.button(key="save_ef_rv").click().run()  # nothing typed: it just catches up
    assert "300000" in path.read_text() and "changed on disk" not in warnings_of(untouched)
    # And the next edit saves without a false conflict.
    old.number_input(key="ef_rv").set_value(350_000)
    old.button(key="save_ef_rv").click().run()
    old.number_input(key="ef_rv").set_value(360_000)
    old.button(key="save_ef_rv").click().run()
    assert "360000" in path.read_text()


def test_new_year_follows_a_corrected_salary(fake_data_dir):
    write_years(fake_data_dir, [("rv", 2024, 100_000)], [])
    at = page("views/income.py")
    at.selectbox[0].set_value(2025).run()
    assert set(at.session_state["inc_rv_2025_grid"]["salary"]) == {100_000}
    write_years(fake_data_dir, [("rv", 2024, 120_000)], [])
    at.selectbox[0].set_value(2024).run()
    assert at.session_state["inc_rv_2024_grid"]["salary"].iloc[0] == 120_000  # quietly refreshed
    at.selectbox[0].set_value(2025).run()
    assert set(at.session_state["inc_rv_2025_grid"]["salary"]) == {120_000}
    assert not at.warning


def test_new_year_keeps_what_was_typed_when_last_years_salary_changes(fake_data_dir):
    write_years(fake_data_dir, [("rv", 2024, 100_000)], [])
    at = page("views/income.py")
    at.selectbox[0].set_value(2025).run()
    typed = at.session_state["inc_rv_2025_grid"].copy()
    typed.loc[2, "bonus"] = 50_000
    at.session_state["inc_rv_2025_grid"] = typed
    write_years(fake_data_dir, [("rv", 2024, 120_000)], [])
    at.run()
    assert at.session_state["inc_rv_2025_grid"].loc[2, "bonus"] == 50_000


def test_income_with_edits_warns_and_reloads(fake_data_dir):
    write_years(fake_data_dir, [("rv", 2024, 100_000)], [])
    at = page("views/income.py")
    at.selectbox[0].set_value(2024).run()
    typed = at.session_state["inc_rv_2024_grid"].copy()
    typed.loc[2, "bonus"] = 50_000
    at.session_state["inc_rv_2024_grid"] = typed
    write_years(fake_data_dir, [("rv", 2024, 120_000)], [])
    at.button(key="inc_rv_2024_save").click().run()
    assert "changed on disk" in warnings_of(at)
    assert at.session_state["inc_rv_2024_grid"]["salary"].iloc[0] == 120_000
    assert "120000" in (fake_data_dir / "income.csv").read_text()


def test_budget_grid_follows_the_disk(fake_data_dir):
    at = page("views/budget_projection.py")
    (fake_data_dir / "targets.csv").write_text("profile,year,category,pct\nrv,2024,mfs,100\n")
    at.run()
    grid = at.session_state["plan_rv__grid"].set_index("year")
    assert grid.loc[2024, "mfs"] == 100
    assert "In sync with saved data" in text_of(at)


def test_budget_survives_an_earlier_year_being_added(fake_data_dir):
    write_years(fake_data_dir, [("rv", 2025, 1_000_000)], [])
    at = page("views/budget_projection.py")
    write_years(fake_data_dir, [("rv", 2024, 900_000), ("rv", 2025, 1_000_000)], [])
    at.run()
    assert not at.exception, at.exception
    assert at.session_state["plan_rv__grid"]["year"].min() == 2024


def test_investments_untouched_table_catches_up_without_a_conflict(fake_data_dir):
    write_years(fake_data_dir, [("rv", 2024, 1_000_000)], [("rv", 2024, 100)])
    at = page("views/investments.py")
    at.selectbox[0].set_value(2024).run()
    write_years(fake_data_dir, [("rv", 2024, 1_000_000)], [("rv", 2024, 999)])  # the importer runs
    at.run()
    at.button(key="save_contrib_rv_2024").click().run()
    assert "changed on disk" not in warnings_of(at)
    assert "Saved." in " ".join(s.value for s in at.success)
    assert "999" in (fake_data_dir / "contributions.csv").read_text()


@pytest.mark.parametrize("start", ["views/income.py", "views/budget_projection.py", "views/investments.py"])
def test_household_url_on_any_page_opens_the_household(start, fake_data_dir):
    """No name is on screen, so landing on one person's Dashboard reads as the total."""
    at = AppTest.from_file(str(REPO_ROOT / "app.py"), default_timeout=20)
    at.query_params["profile"] = "rv"
    at.run()
    at.switch_page(start).run()
    at.query_params["profile"] = "household"
    at.run()
    assert not at.exception, at.exception
    assert [t.value for t in at.title] == ["Dashboard"]
    assert at.session_state["active_profile"] == "household"


def test_income_page_opens_with_paise(fake_data_dir):
    write_years(fake_data_dir, [("rv", THIS_YEAR, 100_000.5)], [])
    at = page("views/income.py")
    assert at.session_state[f"inc_rv_{THIS_YEAR}_grid"]["salary"].iloc[0] == 100_000.5


def test_blank_job_change_reads_as_no_and_the_year_can_be_saved(fake_data_dir):
    path = fake_data_dir / "income.csv"
    path.write_text("profile,year,month,salary,bonus,other,job_change\n"
                    f"rv,{THIS_YEAR},1,100000,0,0,\n")
    at = page("views/income.py")
    assert at.checkbox[0].value is False
    at.button(key=f"inc_rv_{THIS_YEAR}_save").click().run()
    assert "changed on disk" not in warnings_of(at)
    assert "Saved" in " ".join(s.value for s in at.success)
