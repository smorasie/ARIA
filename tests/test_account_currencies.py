"""Accounts in different currencies, each with its own risk. All synthetic."""

import json

import pytest

from aria import account_repository as accounts
from aria import cli, rule_text
from aria import exchange_rates as rates
from aria import instrument_repository as instruments
from aria import journal as journals
from aria.local import database
from aria.position_calculator import position_calculator
from aria.tools import ToolRunner

PLAN = {"symbol": "TEST", "entry": 20000, "stop": 20020, "target": 19950}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "aria.db")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path)
    database.initialize_database("personal")
    instruments.save_futures_instrument(
        symbol="TEST", name="Test Future", quote_currency="EUR", contract_multiplier=1,
        tick_size=1, initial_margin=900, initial_margin_currency="GBP",
    )


def _account(label, currency, risk=0.01, kind="live"):
    return accounts.create_account(
        account_size=10_000, risk_fraction=risk, leverage=1, account_currency=currency,
        user_name="Sam", kind=kind, label=label, max_margin_fraction=0.5,
    )


def _answers(monkeypatch, *values):
    asked, pending = [], list(values)

    def fake_input(prompt=""):
        asked.append(prompt)
        return pending.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)
    return asked


@pytest.mark.parametrize(
    ("home", "eur", "gbp", "margin"),
    [("GBP", 0.8, None, 900), ("USD", 1.1, 1.25, 1125), ("EUR", 1, 1.2, 1080)],
)
def test_one_instrument_is_sized_in_each_home_currency(folder, home, eur, gbp, margin):
    if gbp:
        rates.save_rate("GBP", home, gbp)

    data, _ = position_calculator(
        _account("A", home),
        instruments.get_instrument("TEST"),
        {"entry": 20000, "stop": 20020, "target": 19950, "quote_to_account_rate": eur},
    )

    assert data["account_currency"] == home
    assert data["margin_per_contract_account"] == margin
    assert data["margin_based_max_contracts"] == int(5000 // margin)


def test_chat_planning_asks_for_each_accounts_own_rates(folder, monkeypatch):
    _account("UK", "GBP")
    us = _account("US", "USD")
    # EUR in USD, then GBP in USD for the margin, then yes to saving.
    asked = _answers(monkeypatch, "1.1", "1.25", "y")

    runner = ToolRunner(us["account_key"])
    runner.record_user_message("Short TEST at 20000, stop 20020, target 19950")
    result = json.loads(runner.run("plan_trade", PLAN))

    assert "USD is 1 EUR" in asked[0]
    assert "USD is 1 GBP" in asked[1]
    journal = journals.load_journal(result["trade_id"])
    assert journal["metadata"]["account_id"] == us["account_key"]
    assert journal["instrument"]["account_currency"] == "USD"
    assert rates.get_rate("EUR", "GBP") is None


def test_plan_command_converts_the_margin(folder, monkeypatch, capsys):
    _account("UK", "GBP")
    _account("US", "USD")
    _answers(monkeypatch, "1.1", "1.25")
    argv = ["plan", "TEST", "--account", "US", "--no-journal",
            "--entry", "20000", "--stop", "20020", "--target", "19950"]

    assert cli.main(argv) == 0
    assert "Planned margin: 4500.00 USD" in capsys.readouterr().out


def test_each_account_keeps_its_own_risk(folder, monkeypatch):
    live = _account("US", "GBP")
    paper = _account("Practice", "GBP", kind="paper")
    rates.save_rate("EUR", "GBP", 0.8)
    _answers(monkeypatch, "y")
    runner = ToolRunner(paper["account_key"])
    runner.record_user_message("Set my risk to 10 percent")
    runner.run("setup_account", {"risk_percent": 10})

    def size(account):
        data, _ = position_calculator(
            accounts.validate_account(account["account_key"]),
            instruments.get_instrument("TEST"),
            {"entry": 20000, "stop": 20020, "target": 19950, "quote_to_account_rate": 0.8},
        )
        return data["risk_percent"], data["max_risk"]

    assert size(paper) == (10, 1000)
    assert size(live) == (1, 100)


@pytest.mark.parametrize("currency", ["CHF", "JPY", "PLN", "USD"])
def test_money_rules_understand_any_currency_code(currency):
    draft = rule_text.parse(f"max daily loss 500 {currency}", [], [])
    assert draft.params == {"unit": "money", "limit": 500, "currency": currency}
