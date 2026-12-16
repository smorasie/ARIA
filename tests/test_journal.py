"""Journal tests. All trade values here are synthetic."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from aria import journal as journals
from aria.position_calculator import futures_entry

NOW = datetime(2026, 1, 5, 9, 7, tzinfo=timezone.utc)
ACCOUNT = {"account_size": 10_000, "risk_fraction": 0.01, "account_currency": "GBP"}
DUMMY_PATH = Path(__file__).parents[1] / "data" / "dummy" / "trade_example.json"


def _calculate(**overrides):
    # Max risk 100 GBP. Risk/contract = (20 + 2) ticks * 1 EUR + 2 EUR = 24 EUR = 19.20 GBP.
    # By risk = floor(100 / 19.20) = 5. Margin 500 EUR = 400 GBP; budget 5,000 GBP -> 12.
    # Reward/contract = 50 - 2 = 48 EUR = 38.40 GBP. R:R = 2.
    values = {
        "entry": 20_000,
        "stop": 20_020,
        "target": 19_950,
        "contract_multiplier": 1,
        "tick_size": 1,
        "quote_currency": "EUR",
        "quote_to_account_rate": 0.8,
        "initial_margin_quote": 500,
        "commission_round_turn_quote": 2,
        "slippage_ticks": 2,
        "instrument": "TEST",
        "instrument_name": "Synthetic Index Future",
        "exchange": "TESTX",
    }
    values.update(overrides)
    data, _ = futures_entry(ACCOUNT, **values)
    return data


@pytest.fixture
def journal_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path)
    return tmp_path


def _close(trade_id="260105-0907", **overrides):
    values = {
        "actual_entry": 20_004,
        "exit_price": 19_960,
        "quantity": 5,
        "opened_at": datetime(2026, 1, 5, 9, 10, tzinfo=timezone.utc),
        "closed_at": datetime(2026, 1, 5, 9, 40, tzinfo=timezone.utc),
    }
    values.update(overrides)
    return journals.close_journal(trade_id, **values)


def _leaf_paths(value, prefix=""):
    if isinstance(value, dict):
        paths = set()
        for key, child in value.items():
            paths |= _leaf_paths(child, f"{prefix}.{key}" if prefix else key)
        return paths
    return {prefix}


def test_file_name_uses_utc_timestamp_and_lower_case_symbol(journal_dir):
    path = journals.create_journal(_calculate(), now=NOW)

    assert path == journal_dir / "260105-0907-test.json"
    assert json.loads(path.read_text(encoding="utf-8"))["trade_id"] == "260105-0907"


def test_planned_journal_maps_calculator_values(journal_dir):
    path = journals.create_journal(
        _calculate(), now=NOW, strategy="Breakdown", session="Morning"
    )
    journal = json.loads(path.read_text(encoding="utf-8"))

    assert journal["metadata"] == {
        "date": "2026-01-05",
        "session": "Morning",
        "account_id": None,
        "account_type": None,
    }
    assert journal["execution"]["status"] == "planned"
    plan = journal["plan"]
    assert plan["strategy"] == "Breakdown"
    assert plan["direction"] == "short"
    assert plan["risk"]["planned_position_size"] == 5
    assert plan["risk"]["planned_risk_quote_currency"] == 120
    assert plan["risk"]["planned_risk_account_currency"] == 96
    assert plan["risk"]["stop_distance_ticks"] == 20
    assert plan["reward"]["risk_reward_ratio"] == 2
    calculation = journal["calculation"]
    assert calculation["account_size_gbp"] == 10_000
    assert calculation["slippage_ticks_allowed"] == 2
    assert calculation["initial_margin_per_contract_gbp"] == 400


def test_potential_profit_is_for_the_whole_position(journal_dir):
    # 5 contracts * 48 EUR = 240 EUR = 192 GBP (not the per-contract 38.40 GBP).
    path = journals.create_journal(_calculate(), now=NOW)
    reward = json.loads(path.read_text(encoding="utf-8"))["plan"]["reward"]

    assert reward["reward_per_unit_quote_currency"] == 48
    assert reward["potential_profit_quote_currency"] == 240
    assert reward["potential_profit_account_currency"] == 192


def test_journal_structure_matches_the_documented_example(journal_dir):
    path = journals.create_journal(_calculate(), now=NOW)
    created = json.loads(path.read_text(encoding="utf-8"))
    example = json.loads(DUMMY_PATH.read_text(encoding="utf-8"))

    assert _leaf_paths(created) == _leaf_paths(example)
    assert created["calculation"] == example["calculation"]
    assert created["plan"]["risk"] == example["plan"]["risk"]
    assert created["plan"]["reward"] == example["plan"]["reward"]


def test_create_never_replaces_an_existing_journal(journal_dir):
    path = journals.create_journal(_calculate(), now=NOW, strategy="First")

    with pytest.raises(journals.JournalExistsError):
        journals.create_journal(_calculate(), now=NOW, strategy="Second")

    assert json.loads(path.read_text(encoding="utf-8"))["plan"]["strategy"] == "First"


def test_zero_contract_plan_creates_no_journal(journal_dir):
    data = _calculate(stop=25_000, target=19_000)
    assert data["contracts"] == 0

    with pytest.raises(ValueError, match="at least one contract"):
        journals.create_journal(data, now=NOW)

    assert list(journal_dir.iterdir()) == []


def test_close_calculates_short_trade_from_prices(journal_dir):
    # Short 20,004 -> 19,960 = 44 points * 5 contracts = 220 EUR = 176 GBP.
    # Fees = 2 EUR * 5 = 10 EUR = 8 GBP. Net = 168 GBP.
    # Fill 4 points above the planned short entry is better than plan: slippage -4.
    # Stop distance from the actual entry = 20,020 - 20,004 = 16.
    journals.create_journal(_calculate(), now=NOW)

    journal = _close(trader_notes=["Held to target"], followed_plan=True)

    assert journal["execution"]["status"] == "closed"
    assert journal["execution"]["opened_at"] == "2026-01-05T09:10Z"
    assert journal["execution"]["closed_at"] == "2026-01-05T09:40Z"
    assert journal["execution"]["actual_entry"] == 20_004
    assert journal["execution"]["quantity"] == 5
    assert journal["execution"]["slippage"] == -4
    assert journal["execution"]["actual_stop_distance"] == 16
    assert journal["result"] == {
        "exit_price": 19_960,
        "gross_pnl": 176,
        "fees": 8,
        "net_pnl": 168,
        "outcome": "win",
    }
    assert journal["review"]["followed_plan"] is True
    assert journal["review"]["trader_notes"] == ["Held to target"]
    assert journals.load_journal("260105-0907") == journal


def test_close_calculates_long_loss_with_worse_fill(journal_dir):
    # Long 20,003 -> 19,990 = -13 points * 2 = -26 EUR = -20.80 GBP.
    # Fees = 4 EUR = 3.20 GBP. Net = -24 GBP. Fill 3 points above plan = +3 slippage.
    journals.create_journal(_calculate(stop=19_980, target=20_050), now=NOW)

    journal = _close(actual_entry=20_003, exit_price=19_990, quantity=2)

    assert journal["execution"]["slippage"] == 3
    assert journal["result"]["gross_pnl"] == -20.8
    assert journal["result"]["fees"] == 3.2
    assert journal["result"]["net_pnl"] == -24
    assert journal["result"]["outcome"] == "loss"


def test_close_uses_closing_rate_when_supplied(journal_dir):
    # 220 EUR gross and 10 EUR fees at 0.9 -> net 189 GBP.
    journals.create_journal(_calculate(), now=NOW)

    journal = _close(quote_to_account_rate=0.9)

    assert journal["result"]["net_pnl"] == 189


def test_realised_pnl_from_platform_is_net_and_leaves_costs_unknown(journal_dir):
    journals.create_journal(_calculate(), now=NOW)

    journal = _close(realised_pnl=-12.5)

    assert journal["result"]["net_pnl"] == -12.5
    assert journal["result"]["gross_pnl"] is None
    assert journal["result"]["fees"] is None
    assert journal["result"]["outcome"] == "loss"


def test_break_even_outcome(journal_dir):
    journals.create_journal(_calculate(), now=NOW)

    assert _close(realised_pnl=0)["result"]["outcome"] == "breakeven"


def test_closed_journal_cannot_be_closed_again(journal_dir):
    journals.create_journal(_calculate(), now=NOW)
    first = _close()

    with pytest.raises(journals.JournalStateError, match="closed"):
        _close(exit_price=1)

    assert journals.load_journal("260105-0907") == first


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"actual_entry": 0}, "actual_entry"),
        ({"exit_price": float("nan")}, "exit_price"),
        ({"quantity": 0}, "quantity"),
        ({"quantity": 1.5}, "quantity"),
        ({"quote_to_account_rate": -1}, "quote_to_account_rate"),
        ({"realised_pnl": float("inf")}, "realised_pnl"),
        (
            {"closed_at": datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)},
            "before opening",
        ),
    ],
)
def test_invalid_close_leaves_journal_unchanged(journal_dir, overrides, message):
    path = journals.create_journal(_calculate(), now=NOW)
    original = path.read_bytes()

    with pytest.raises(ValueError, match=message):
        _close(**overrides)

    assert path.read_bytes() == original
    assert [item.name for item in journal_dir.iterdir()] == [path.name]


def test_planned_journals_excludes_closed_and_unrelated_files(journal_dir):
    journals.create_journal(_calculate(), now=NOW)
    later = NOW.replace(minute=30)
    journals.create_journal(_calculate(), now=later)
    _close("260105-0907")
    (journal_dir / "notes.json").write_text("not a journal", encoding="utf-8")

    assert [item["trade_id"] for item in journals.planned_journals()] == ["260105-0930"]


@pytest.mark.parametrize("trade_id", ["*", "../260105-0907", "260105", ""])
def test_malformed_trade_ids_are_rejected(journal_dir, trade_id):
    with pytest.raises(ValueError, match="Trade ID"):
        journals.journal_path(trade_id)


def test_unknown_trade_id_is_reported(journal_dir):
    with pytest.raises(journals.JournalNotFoundError):
        journals.journal_path("260105-0907")


def test_parse_utc_time():
    expected = datetime(2026, 1, 5, 9, 10, tzinfo=timezone.utc)

    assert journals.parse_utc_time("09:10", "2026-01-05") == expected
    assert journals.parse_utc_time("2026-01-05 09:10", "2025-12-31") == expected
    with pytest.raises(ValueError, match="Could not read time"):
        journals.parse_utc_time("9am", "2026-01-05")
