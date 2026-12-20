"""Forex pairs through chat, the command line and the journal. All synthetic."""

import json

import pytest

from aria import account_repository as accounts
from aria import assistant, cli, forex
from aria import exchange_rates as rates
from aria import journal as journals
from aria.local import database
from aria.tools import ToolRunner


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "aria.db")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path)
    monkeypatch.setattr("builtins.input", _accept)
    database.initialize_database("personal")


def _accept(prompt=""):
    """Say yes to yes/no questions and press Enter on the rest."""
    if "How many" in prompt:
        pytest.fail(f"A rate was asked for: {prompt}")
    return "y" if "/" in prompt and "]:" in prompt else ""


def _account(currency="GBP", label="UK"):
    return accounts.create_account(
        account_size=10_000, risk_fraction=0.01, leverage=1, account_currency=currency,
        user_name="Sam", kind="live", label=label, max_margin_fraction=0.5,
    )


def _plan(account, said="long EURUSD at 1.0800 stop 1.0780 target 1.0850", **changes):
    runner = ToolRunner(account["account_key"])
    runner.record_user_message(said)
    arguments = {"symbol": "EURUSD", "entry": 1.08, "stop": 1.078, "target": 1.085, **changes}
    return json.loads(runner.run("plan_trade", arguments))


def test_a_pair_is_planned_without_saving_an_instrument(folder):
    account = _account("USD", "US")

    result = _plan(account)

    journal = journals.load_journal(result["trade_id"])
    assert journal["instrument"]["base_currency"] == "EUR"
    assert journal["plan"]["risk"]["planned_position_size"] == 50_000
    assert journal["plan"]["risk"]["planned_risk_account_currency"] == 100
    assert journal["calculation"]["planned_margin_usd"] == 1800


@pytest.mark.parametrize("said", ["eur/usd 1.08 1.078 1.085", "Eur Usd 1.08, 1.078, 1.085"])
def test_ways_of_typing_a_pair(folder, said):
    result = _plan(_account("USD"), said, symbol="EUR/USD")

    assert result["contracts"] == 50_000


def test_a_pair_the_user_never_typed_is_not_planned(folder):
    result = _plan(_account("USD"), "1.08 1.078 1.085")

    assert "Which instrument" in result["needs_instrument"]


def test_a_cross_pair_asks_for_the_quote_rate(folder, monkeypatch):
    asked = []
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt="": asked.append(prompt) or ("0.8" if "How many" in prompt else "y"),
    )

    result = _plan(_account("GBP"))  # EURUSD on a GBP account

    assert "GBP is 1 USD" in asked[0]
    assert journals.load_journal(result["trade_id"])["calculation"]["quote_to_account_rate"] == 0.8


def test_the_command_line_plans_a_pair(folder, capsys):
    _account("USD")

    assert cli.main(["plan", "eurusd", "--entry", "1.08", "--stop", "1.078",
                     "--target", "1.085", "--spread", "1", "--no-journal"]) == 0

    assert "47,619 EUR" in capsys.readouterr().out


def test_a_pair_is_not_saved_as_a_futures_contract(folder, capsys):
    _account("USD")

    assert cli.main(["instrument", "add", "GBPEUR", "--name", "x", "--quote-currency",
                     "EUR", "--multiplier", "1000", "--tick-size", "0.0001", "--margin", "3"]) != 0


@pytest.mark.parametrize(
    ("text", "units"), [("63400", 63_400), ("63,400", 63_400), ("0.5 lots", 50_000), ("1 lot", 100_000)]
)
def test_sizes_in_units_or_lots(text, units):
    assert forex.parse_size(text) == units
