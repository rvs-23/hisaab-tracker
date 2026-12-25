"""Tests for scripts/import_tradebook.py — the Zerodha tradebook importer.

Every test runs against a throwaway tmp_path data folder (config.yaml +
profiles/ + CSVs) and a synthetic tradebook CSV; the real DATA_DIR is never
touched.
"""

import pandas as pd
import pytest

from scripts import import_tradebook as imp
import storage

TRADEBOOK_HEADER = "symbol,isin,trade_date,exchange,segment,series,trade_type,quantity,price\n"


@pytest.fixture
def data_root(tmp_path):
    (tmp_path / "config.yaml").write_text(
        "categories: [us_market, indian_stocks, mfs, fixed_deposit, epf, ppf, nps, gold_metals]\n"
    )
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "rv.yaml").write_text(
        "name: Rv\nbirth_year: 1998\nforward_increment_pct: 5\n"
        "default_target: {mfs: 100}\n"
    )
    return tmp_path


def write_tradebook(tmp_path, rows: str, name="tradebook.csv"):
    path = tmp_path / name
    path.write_text(TRADEBOOK_HEADER + rows)
    return path


def test_net_math(tmp_path):
    csv = write_tradebook(
        tmp_path,
        "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n"
        "INFY,INE1,2024-06-01,NSE,EQ,EQ,sell,4,1600\n",
    )
    df = imp.read_tradebook(csv)
    buys, sells, net, other = imp.year_totals(df, 2024)
    assert buys == 15000  # 10*1500
    assert sells == 6400  # 4*1600
    assert net == 8600
    assert other == {}


def test_year_filtering_reports_other_years(tmp_path):
    csv = write_tradebook(
        tmp_path,
        "INFY,INE1,2023-05-01,NSE,EQ,EQ,buy,5,1000\n"
        "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n"
        "INFY,INE1,2025-01-01,NSE,EQ,EQ,buy,2,1800\n",
    )
    df = imp.read_tradebook(csv)
    buys, sells, net, other = imp.year_totals(df, 2024)
    assert buys == 15000
    assert net == 15000
    assert other == {2023: 1, 2025: 1}


def test_auto_category_from_segment_eq(tmp_path):
    csv = write_tradebook(tmp_path, "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n")
    df = imp.read_tradebook(csv)
    in_year = df[pd.to_datetime(df["trade_date"]).dt.year == 2024]
    cat = imp.detect_category(in_year, None, ["indian_stocks", "mfs"])
    assert cat == "indian_stocks"


def test_auto_category_from_segment_mf(tmp_path):
    csv = write_tradebook(tmp_path, "PARAG,INF1,2024-03-01,NSE,MF,MF,buy,100,50\n")
    df = imp.read_tradebook(csv)
    in_year = df[pd.to_datetime(df["trade_date"]).dt.year == 2024]
    cat = imp.detect_category(in_year, None, ["indian_stocks", "mfs"])
    assert cat == "mfs"


def test_category_override_wins(tmp_path):
    csv = write_tradebook(tmp_path, "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n")
    df = imp.read_tradebook(csv)
    in_year = df[pd.to_datetime(df["trade_date"]).dt.year == 2024]
    cat = imp.detect_category(in_year, "gold_metals", ["indian_stocks", "gold_metals"])
    assert cat == "gold_metals"


def test_category_override_must_be_known(tmp_path):
    csv = write_tradebook(tmp_path, "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n")
    df = imp.read_tradebook(csv)
    in_year = df[pd.to_datetime(df["trade_date"]).dt.year == 2024]
    with pytest.raises(ValueError, match="not in config.yaml"):
        imp.detect_category(in_year, "not_a_category", ["indian_stocks"])


def test_mixed_segments_without_override_is_an_error(tmp_path):
    csv = write_tradebook(
        tmp_path,
        "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n"
        "PARAG,INF1,2024-03-01,NSE,MF,MF,buy,100,50\n",
    )
    df = imp.read_tradebook(csv)
    in_year = df[pd.to_datetime(df["trade_date"]).dt.year == 2024]
    with pytest.raises(ValueError, match="mixes categories"):
        imp.detect_category(in_year, None, ["indian_stocks", "mfs"])


def test_full_run_writes_via_storage(tmp_path, data_root):
    csv = write_tradebook(
        tmp_path,
        "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n"
        "INFY,INE1,2024-06-01,NSE,EQ,EQ,sell,4,1600\n",
    )
    code = imp.run(csv, "rv", 2024, None, replace=False, dry_run=False, root=data_root)
    assert code == 0
    df = pd.read_csv(data_root / "contributions.csv")
    row = df[(df["profile"] == "rv") & (df["year"] == 2024) & (df["category"] == "indian_stocks")]
    assert len(row) == 1
    assert row.iloc[0]["amount"] == 8600
    assert "Zerodha tradebook net" in row.iloc[0]["notes"]
    # Rides the audit log like any other save.
    assert (data_root / "changes.jsonl").exists()


def test_refuse_existing_without_replace(tmp_path, data_root):
    existing = pd.DataFrame([
        {"year": 2024, "profile": "rv", "category": "indian_stocks", "amount": 5000, "notes": "manual"},
    ])
    storage.save_contributions(data_root, existing)

    csv = write_tradebook(tmp_path, "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n")
    code = imp.run(csv, "rv", 2024, None, replace=False, dry_run=False, root=data_root)
    assert code == 1
    df = pd.read_csv(data_root / "contributions.csv")
    assert df.iloc[0]["amount"] == 5000  # untouched


def test_replace_swaps_the_one_row(tmp_path, data_root):
    existing = pd.DataFrame([
        {"year": 2024, "profile": "rv", "category": "indian_stocks", "amount": 5000, "notes": "manual"},
        {"year": 2024, "profile": "rv", "category": "mfs", "amount": 7000, "notes": "manual mfs"},
    ])
    storage.save_contributions(data_root, existing)

    csv = write_tradebook(tmp_path, "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n")
    code = imp.run(csv, "rv", 2024, None, replace=True, dry_run=False, root=data_root)
    assert code == 0
    df = pd.read_csv(data_root / "contributions.csv")
    stocks = df[(df["category"] == "indian_stocks")]
    assert len(stocks) == 1
    assert stocks.iloc[0]["amount"] == 15000
    mfs = df[df["category"] == "mfs"]
    assert mfs.iloc[0]["amount"] == 7000  # other category row untouched


def test_dry_run_writes_nothing(tmp_path, data_root):
    csv = write_tradebook(tmp_path, "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n")
    code = imp.run(csv, "rv", 2024, None, replace=False, dry_run=True, root=data_root)
    assert code == 0
    assert not (data_root / "contributions.csv").exists()
    assert not (data_root / "changes.jsonl").exists()


def test_negative_net_refused(tmp_path, data_root):
    csv = write_tradebook(
        tmp_path,
        "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,4,1000\n"
        "INFY,INE1,2024-06-01,NSE,EQ,EQ,sell,10,1000\n",
    )
    code = imp.run(csv, "rv", 2024, None, replace=False, dry_run=False, root=data_root)
    assert code == 1
    assert not (data_root / "contributions.csv").exists()


def test_unknown_profile_refused(tmp_path, data_root):
    csv = write_tradebook(tmp_path, "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n")
    code = imp.run(csv, "not_a_person", 2024, None, replace=False, dry_run=False, root=data_root)
    assert code == 1


def test_gold_funds_get_their_own_row_with_holdings_in_notes(tmp_path, data_root):
    (data_root / "config.yaml").write_text(
        "categories: [us_market, indian_stocks, mfs, fixed_deposit, epf, ppf, nps, gold_metals]\n")
    csv = write_tradebook(
        tmp_path,
        "UTI NIFTY 50 INDEX FUND-DIRECT GROWTH PLAN-GROWTH,INF1,2026-06-01,BSE,MF,,buy,10,100\n"
        "NIPPON INDIA GOLD SAVINGS FUND DIRECT PLAN GROWTH,INF2,2026-06-01,BSE,MF,,buy,5,40\n",
    )
    assert imp.run(csv, "rv", 2026, None, replace=False, dry_run=False, root=data_root) == 0
    df = pd.read_csv(data_root / "contributions.csv").set_index("category")
    assert df.loc["mfs", "amount"] == 1000
    assert df.loc["gold_metals", "amount"] == 200
    assert "Uti Nifty 50 Index Fund 1,000" in df.loc["mfs", "notes"]
    assert "Nippon India Gold Savings Fund 200" in df.loc["gold_metals", "notes"]


def test_gold_etfs_on_the_stock_segment_go_to_gold(tmp_path):
    csv = write_tradebook(
        tmp_path,
        "GOLDCASE,INE1,2026-03-01,NSE,EQ,EQ,buy,10,20\n"
        "SILVERIETF,INE2,2026-03-01,NSE,EQ,EQ,buy,1,50\n"
        "GOLDIAM,INE3,2026-03-01,NSE,EQ,EQ,buy,1,300\n",
    )
    df = imp.read_tradebook(csv)
    parts = imp.split_by_category(df, None, ["indian_stocks", "mfs", "gold_metals"])
    assert sorted(parts["gold_metals"]["symbol"]) == ["GOLDCASE", "SILVERIETF"]
    assert list(parts["indian_stocks"]["symbol"]) == ["GOLDIAM"]  # a jeweller, not an ETF


def test_arbitrage_and_debt_funds_get_their_own_row(tmp_path):
    csv = write_tradebook(
        tmp_path,
        "PARAG PARIKH FLEXI CAP FUND - DIRECT PLAN,INF1,2027-02-01,BSE,MF,,buy,10,100\n"
        "KOTAK EQUITY ARBITRAGE FUND - DIRECT PLAN,INF2,2027-02-01,BSE,MF,,buy,5,40\n"
        "PARAG PARIKH LIQUID FUND - DIRECT PLAN,INF3,2027-02-01,BSE,MF,,buy,1,50\n",
    )
    df = imp.read_tradebook(csv)
    parts = imp.split_by_category(df, None, ["mfs", "gold_metals", "debt_funds"])
    assert list(parts["mfs"]["symbol"]) == ["PARAG PARIKH FLEXI CAP FUND - DIRECT PLAN"]
    assert sorted(parts["debt_funds"]["symbol"]) == ["KOTAK EQUITY ARBITRAGE FUND - DIRECT PLAN",
                                                     "PARAG PARIKH LIQUID FUND - DIRECT PLAN"]


def test_no_fills_in_the_year_is_refused(tmp_path, data_root):
    existing = pd.DataFrame([{"year": 2025, "profile": "rv", "category": "mfs", "amount": 500000,
                              "notes": "kept", "details": "Q&A"}])
    storage.save_contributions(data_root, existing)
    csv = write_tradebook(tmp_path, "PARAG,INF1,2026-03-01,NSE,MF,MF,buy,100,50\n")
    assert imp.run(csv, "rv", 2025, "mfs", replace=True, dry_run=False, root=data_root) == 1
    assert pd.read_csv(data_root / "contributions.csv").iloc[0]["amount"] == 500000


def test_replace_keeps_details(tmp_path, data_root):
    existing = pd.DataFrame([{"year": 2024, "profile": "rv", "category": "indian_stocks",
                              "amount": 5000, "notes": "manual", "details": "Q&A kept"}])
    storage.save_contributions(data_root, existing)
    csv = write_tradebook(tmp_path, "INFY,INE1,2024-03-01,NSE,EQ,EQ,buy,10,1500\n")
    assert imp.run(csv, "rv", 2024, None, replace=True, dry_run=False, root=data_root) == 0
    assert pd.read_csv(data_root / "contributions.csv").iloc[0]["details"] == "Q&A kept"


@pytest.mark.parametrize("symbol, isin, segment, category", [
    ("HDFCGOLD", "INF179KC1981", "EQ", "gold_metals"),
    ("SETFGOLD", "INF200KA16D8", "EQ", "gold_metals"),
    ("HDFCSILVER", "INF179KC1DI3", "EQ", "gold_metals"),
    ("TATSILV", "INF277KA1984", "EQ", "gold_metals"),
    ("GOLDBEES", "", "EQ", "gold_metals"),  # no ISIN: the ETF suffix still tells
    ("SGBDE31III", "IN0020230184", "EQ", "gold_metals"),
    ("LIQUIDBEES", "INF732E01037", "EQ", "debt_funds"),
    ("LIQUIDCASE", "INF0R8F01034", "EQ", "debt_funds"),
    ("NIFTYBEES", "INF204KB14I2", "EQ", "indian_stocks"),
    ("SKYGOLD", "INE01IU01018", "EQ", "indian_stocks"),  # a jeweller, not an ETF
    ("GOLDIAM", "INE025B01025", "EQ", "indian_stocks"),
    ("HDFC SHORT TERM DEBT FUND - DIRECT PLAN", "INF1", "MF", "debt_funds"),
    ("ICICI PRUDENTIAL SAVINGS FUND", "INF1", "MF", "debt_funds"),
    ("SBI MAGNUM MEDIUM DURATION FUND", "INF1", "MF", "debt_funds"),
    ("BHARAT BOND ETF FOF", "INF1", "MF", "debt_funds"),
    ("HDFC EQUITY SAVINGS FUND", "INF1", "MF", "mfs"),
    ("NIPPON INDIA GOLD SAVINGS FUND", "INF1", "MF", "gold_metals"),
    ("PARAG PARIKH FLEXI CAP FUND", "INF1", "MF", "mfs"),
])
def test_each_holding_lands_in_its_category(tmp_path, symbol, isin, segment, category):
    csv = write_tradebook(tmp_path, f"{symbol},{isin},2026-03-01,NSE,{segment},EQ,buy,1,100\n")
    parts = imp.split_by_category(imp.read_tradebook(csv), None,
                                  ["indian_stocks", "mfs", "gold_metals", "debt_funds"])
    assert list(parts) == [category]


def test_futures_and_options_are_refused(tmp_path, data_root):
    csv = write_tradebook(tmp_path, "INFY,INE1,2026-03-01,NSE,EQ,EQ,buy,10,1500\n"
                                    "NIFTY26DECFUT,,2026-03-01,NFO,FO,,buy,75,26000\n")
    assert imp.run(csv, "rv", 2026, None, replace=False, dry_run=False, root=data_root) == 1
    assert not (data_root / "contributions.csv").exists()
