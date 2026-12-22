"""End-to-end tests of the terminal commands. All trade values are synthetic."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from aria import cli
from aria import exchange_rates as rates
from aria import journal as journals
from aria.local import database

INSTRUMENT = [
    "instrument", "add", "TEST",
    "--name", "Synthetic Index Future",
    "--quote-currency", "EUR",
    "--multiplier", "1",
    "--tick-size", "1",
    "--margin", "500",
    "--commission", "2",
    "--slippage-ticks", "2",
    "--exchange", "TESTX",
]  # fmt: skip
PLAN = ["plan", "test", "--entry", "20000", "--stop", "20020", "--target", "19950",
        "--rate", "0.8", "--strategy", "Breakdown"]  # fmt: skip


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db" / "aria.sqlite3")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path / "journals")
    return tmp_path / "journals"


@pytest.fixture
def answers(monkeypatch):
    """Feed scripted answers to prompts; running out raises EOFError like a closed stdin."""

    def install(*values):
        pending = list(values)

        def fake_input(_prompt=""):
            if not pending:
                raise EOFError
            return pending.pop(0)

        monkeypatch.setattr("builtins.input", fake_input)
        return pending

    install()
    return install


def _ready():
    assert cli.main(["setup", "--account-size", "10000", "--risk-percent", "1",
                     "--currency", "GBP", "--kind", "paper"]) == 0  # fmt: skip
    assert cli.main(INSTRUMENT) == 0


def _only_journal(directory):
    files = list(directory.glob("*.json"))
    assert len(files) == 1
    return files[0], json.loads(files[0].read_text(encoding="utf-8"))


def test_delete_can_select_a_plan_when_multiple_journals_are_open(workspace, answers):
    _ready()
    assert cli.main(PLAN) == 0
    path, journal = _only_journal(workspace)
    other_id = "250101-1000"
    other_path = workspace / f"{other_id}-test.json"
    other_path.write_text(json.dumps({**journal, "trade_id": other_id}))

    answers(other_id, "yes")
    assert cli.main(["delete"]) == 0
    assert not other_path.exists()
    assert path.exists()


@pytest.mark.parametrize("status", ["closed", "not_taken"])
def test_delete_rechecks_status_after_confirmation(workspace, monkeypatch, capsys, status):
    _ready()
    assert cli.main(PLAN) == 0
    path, journal = _only_journal(workspace)

    def change_status_and_confirm(_prompt):
        journal["execution"]["status"] = status
        path.write_text(json.dumps(journal))
        return "yes"

    monkeypatch.setattr("builtins.input", change_status_and_confirm)
    assert cli.main(["delete", journal["trade_id"]]) == 1
    assert json.loads(path.read_text()) == journal
    assert "Only open plans can be deleted." in capsys.readouterr().err


def test_plan_prints_size_and_creates_journal(workspace, answers, capsys):
    _ready()

    assert cli.main(PLAN) == 0

    output = capsys.readouterr().out
    assert "Position size: 5 contract(s)" in output
    assert "Journal created" in output
    path, journal = _only_journal(workspace)
    assert path.name == f"{journal['trade_id']}-test.json"
    assert journal["plan"]["strategy"] == "Breakdown"
    assert journal["plan"]["risk"]["planned_position_size"] == 5
    assert journal["execution"]["status"] == "planned"


def test_plan_asks_for_missing_values_and_notes(workspace, answers):
    _ready()
    answers(
        "not a number", "20000", "20020", "19950", "0.8",  # numbers, one retry
        "Breakdown",  # strategy
        "5m", "", "Bearish", "", "",  # market context
        "First point", "Second point", "",  # observations
        "", # hypothesis
        "- Above 20020", "",  # invalidation
    )  # fmt: skip

    assert cli.main(["plan", "TEST", "--notes"]) == 0

    _, journal = _only_journal(workspace)
    assert journal["plan"]["entry"]["planned_price"] == 20000
    assert journal["market_context"]["timeframe"] == "5m"
    assert journal["market_context"]["market_condition"] is None
    assert journal["analysis"]["observation"] == ["First point", "Second point"]
    assert journal["analysis"]["hypothesis"] == []
    assert journal["analysis"]["invalidation"] == ["Above 20020"]


def test_matching_currency_does_not_ask_for_a_rate(workspace, answers, capsys):
    assert cli.main(["setup", "--account-size", "10000", "--risk-percent", "1",
                     "--currency", "EUR", "--kind", "paper"]) == 0  # fmt: skip
    assert cli.main(INSTRUMENT) == 0
    args = ["plan", "TEST", "--entry", "20000", "--stop", "20020", "--target", "19950",
            "--strategy", "Breakdown"]  # fmt: skip

    assert cli.main(args) == 0

    _, journal = _only_journal(workspace)
    assert journal["calculation"]["quote_to_account_rate"] == 1


def test_no_journal_flag_only_calculates(workspace, answers, capsys):
    _ready()

    assert cli.main([*PLAN, "--no-journal"]) == 0

    assert "Position size: 5 contract(s)" in capsys.readouterr().out
    assert not workspace.exists() or not list(workspace.iterdir())


def test_zero_size_shows_warning_and_creates_no_journal(workspace, answers, capsys):
    _ready()
    args = ["plan", "TEST", "--entry", "20000", "--stop", "25000", "--target", "19000",
            "--rate", "0.8"]  # fmt: skip

    assert cli.main(args) == 0

    output = capsys.readouterr().out
    assert "One contract exceeds the configured risk limit" in output
    assert "No journal created" in output
    assert not workspace.exists() or not list(workspace.iterdir())


def test_plan_without_account_explains_the_problem(workspace, answers, capsys):
    assert cli.main([*INSTRUMENT, "--margin-currency", "GBP"]) == 0

    assert cli.main(PLAN) == 1

    assert "No account profile" in capsys.readouterr().err


def test_plan_with_unknown_instrument_explains_the_problem(workspace, answers, capsys):
    assert cli.main(["setup", "--account-size", "10000", "--risk-percent", "1",
                     "--currency", "GBP", "--kind", "paper"]) == 0  # fmt: skip

    assert cli.main(PLAN) == 1

    assert "No saved instrument named TEST" in capsys.readouterr().err


def test_plan_rejects_bad_prices_without_a_journal(workspace, answers, capsys):
    _ready()
    args = ["plan", "TEST", "--entry", "20000", "--stop", "20000", "--target", "19950",
            "--rate", "0.8"]  # fmt: skip

    assert cli.main(args) == 1

    assert "Stop cannot equal entry" in capsys.readouterr().err
    assert not workspace.exists() or not list(workspace.iterdir())


def test_close_with_prompts_updates_journal(workspace, answers, capsys):
    _ready()
    assert cli.main(PLAN) == 0
    _, planned = _only_journal(workspace)
    answers(
        "20004", "19960", "5", "09:10", "09:40",  # prices, contracts and times
        "",  # P&L not supplied, so calculate it
        "Waited for confirmation", "- Exit was early", "",  # thoughts
        "y",  # followed the plan
        "Moved the stop", "",  # mistakes
        "Anxious", "Impatient", "",  # how they felt
        "Trust the stop", "",  # lesson
    )  # fmt: skip

    assert cli.main(["close"]) == 0

    output = capsys.readouterr().out
    assert "Trade closed: win | net 168.00 GBP (calculated, estimate)" in output
    _, journal = _only_journal(workspace)
    date = planned["metadata"]["date"]
    assert journal["execution"]["status"] == "closed"
    assert journal["execution"]["opened_at"] == f"{date}T09:10Z"
    assert journal["execution"]["closed_at"] == f"{date}T09:40Z"
    assert journal["result"]["net_pnl"] == 168
    assert journal["review"]["trader_notes"] == [
        "Waited for confirmation",
        "Exit was early",
    ]
    assert journal["review"]["followed_plan"] is True
    assert journal["review"]["mistakes"] == ["Moved the stop"]
    assert journal["review"]["emotional_state"] == ["Anxious", "Impatient"]
    assert journal["review"]["lesson"] == ["Trust the stop"]


def test_close_asks_again_after_typos_and_keeps_notes(workspace, answers, capsys):
    _ready()
    assert cli.main(PLAN) == 0
    answers(
        "20004", "19960",
        "1.5", "5",  # contracts: not whole, then correct
        "9am", "09:10",  # opening time: unreadable, then correct
        "09:00", "09:40",  # closing time: before opening, then correct
        "abc", "-85.5",  # P&L: not a number, then correct
        "Kept note", "",
        "", "", "", "",  # followed the plan, mistakes, feelings, lesson: skipped
    )  # fmt: skip

    assert cli.main(["close"]) == 0

    output = capsys.readouterr().out
    assert "whole number" in output
    assert "Could not read time" in output
    assert "before opening" in output
    assert "'abc' is not a number" in output
    _, journal = _only_journal(workspace)
    assert journal["execution"]["quantity"] == 5
    assert journal["execution"]["closed_at"].endswith("T09:40Z")
    assert journal["result"]["net_pnl"] == -85.5
    assert journal["review"]["trader_notes"] == ["Kept note"]


def test_close_rejects_bad_time_flag_before_asking_for_notes(workspace, answers, capsys):
    _ready()
    assert cli.main(PLAN) == 0
    path, _ = _only_journal(workspace)
    original = path.read_bytes()

    code = cli.main(["close", "--entry", "20004", "--exit", "19960", "--quantity", "5",
                     "--opened", "9am", "--closed", "09:40"])  # fmt: skip

    assert code == 1
    assert "Could not read time" in capsys.readouterr().err
    assert path.read_bytes() == original


def test_close_with_flags_and_platform_pnl(workspace, answers, capsys):
    _ready()
    assert cli.main(PLAN) == 0
    _, planned = _only_journal(workspace)
    answers("", "", "", "", "")  # no thoughts; every review question skipped

    code = cli.main(["close", planned["trade_id"], "--entry", "20004", "--exit", "20024",
                     "--quantity", "5", "--opened", "09:10", "--closed", "09:40",
                     "--pnl", "-85.5"])  # fmt: skip

    assert code == 0
    assert "net -85.50 GBP (from your platform)" in capsys.readouterr().out
    _, journal = _only_journal(workspace)
    assert journal["result"]["net_pnl"] == -85.5
    assert journal["result"]["gross_pnl"] is None
    assert journal["review"]["followed_plan"] is None


def test_close_with_several_planned_trades_asks_which(workspace, answers, capsys):
    _ready()
    assert cli.main(PLAN) == 0
    _, first = _only_journal(workspace)
    # A second plan with a different trade ID, written by hand to avoid waiting a minute.
    other_id = "260101-0000"
    other = {**first, "trade_id": other_id}
    (workspace / f"{other_id}-test.json").write_text(json.dumps(other), encoding="utf-8")
    answers(other_id, "20004", "19960", "5", "09:10", "09:40", "", "", "", "", "", "")

    assert cli.main(["close"]) == 0

    output = capsys.readouterr().out
    assert "Planned trades:" in output
    assert journals.load_journal(other_id)["execution"]["status"] == "closed"
    assert journals.load_journal(first["trade_id"])["execution"]["status"] == "planned"


def test_close_with_nothing_planned_explains_the_problem(workspace, answers, capsys):
    assert cli.main(["close"]) == 1

    assert "No planned trades" in capsys.readouterr().err


def test_cancelling_a_close_leaves_the_journal_unchanged(workspace, answers, capsys):
    _ready()
    assert cli.main(PLAN) == 0
    path, _ = _only_journal(workspace)
    original = path.read_bytes()
    answers("20004")  # then stdin ends

    assert cli.main(["close"]) == 1

    assert "Nothing was changed" in capsys.readouterr().err
    assert path.read_bytes() == original


def test_setup_updates_only_what_is_supplied_and_confirms(workspace, answers, capsys):
    assert cli.main(["setup", "--account-size", "10000", "--risk-percent", "1",
                     "--currency", "GBP", "--kind", "paper"]) == 0  # fmt: skip

    assert cli.main(["setup", "--account-size", "12000"]) == 0

    assert "12,000.00 GBP | risk 1% | leverage 1" in capsys.readouterr().out


def test_instrument_list(workspace, answers, capsys):
    assert cli.main(["instrument", "list"]) == 0
    assert "No instruments saved" in capsys.readouterr().out

    assert cli.main([*INSTRUMENT, "--margin-currency", "GBP"]) == 0
    assert cli.main(["instrument", "list"]) == 0
    assert "TEST: Synthetic Index Future (EUR)" in capsys.readouterr().out


def _set_rate_age(hours):
    rates.save_rate(
        "EUR", "GBP", 0.5, now=datetime.now(timezone.utc) - timedelta(hours=hours)
    )


PRICES = ["plan", "TEST", "--entry", "20000", "--stop", "20020", "--target", "19950",
          "--strategy", "Breakdown"]  # fmt: skip


def test_plan_asks_for_a_rate_it_does_not_have_and_saves_it(workspace, answers, capsys):
    _ready()
    answers("0", "abc", "0.8")  # invalid answers are asked again

    assert cli.main(PRICES) == 0

    assert "greater than zero" in capsys.readouterr().out
    _, journal = _only_journal(workspace)
    assert journal["calculation"]["quote_to_account_rate"] == 0.8
    assert rates.get_rate("EUR", "GBP")["home_per_unit"] == 0.8


def test_plan_uses_a_rate_updated_within_twelve_hours(workspace, answers, capsys):
    _ready()
    _set_rate_age(hours=11)

    assert cli.main(PRICES) == 0  # no answers supplied: it must not ask

    assert "Using 1 EUR = 0.5 GBP" in capsys.readouterr().out
    _, journal = _only_journal(workspace)
    assert journal["calculation"]["quote_to_account_rate"] == 0.5


def test_plan_asks_again_when_the_rate_is_over_twelve_hours_old(workspace, answers, monkeypatch):
    _ready()
    _set_rate_age(hours=13)
    prompts_seen = []
    pending = ["0.8"]

    def fake_input(prompt=""):
        prompts_seen.append(prompt)
        return pending.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)

    assert cli.main(PRICES) == 0

    assert "How many GBP is 1 EUR right now? (last: 0.5, 13 hours ago)" in prompts_seen[0]
    _, journal = _only_journal(workspace)
    assert journal["calculation"]["quote_to_account_rate"] == 0.8


def test_margin_defaults_to_home_currency_and_is_not_converted(workspace, answers):
    # Margin 500 GBP stays 500 GBP; at the 0.8 rate that is 625 EUR.
    _ready()

    assert cli.main(PLAN) == 0

    _, journal = _only_journal(workspace)
    assert journal["calculation"]["initial_margin_per_contract_gbp"] == 500
    assert journal["calculation"]["initial_margin_quote"] == 625


def test_instrument_needs_home_currency_for_default_margin_currency(workspace, answers, capsys):
    assert cli.main(INSTRUMENT) == 1

    assert "home currency" in capsys.readouterr().err


def test_close_asks_for_a_new_rate_when_the_saved_one_is_old(workspace, answers, capsys):
    _ready()
    assert cli.main(PLAN) == 0
    _set_rate_age(hours=13)
    answers("20004", "19960", "5", "09:10", "09:40", "", "0.9", "", "", "", "", "")

    assert cli.main(["close"]) == 0

    # 220 EUR gross and 10 EUR fees at 0.9 -> net 189 GBP.
    _, journal = _only_journal(workspace)
    assert journal["result"]["net_pnl"] == 189


def test_close_with_platform_pnl_does_not_need_a_rate(workspace, answers):
    _ready()
    assert cli.main(PLAN) == 0
    _set_rate_age(hours=13)
    answers("20004", "19960", "5", "09:10", "09:40", "-85.5", "", "", "", "", "")

    assert cli.main(["close"]) == 0

    _, journal = _only_journal(workspace)
    assert journal["result"]["net_pnl"] == -85.5


def test_rate_command_sets_and_lists(workspace, answers, capsys):
    _ready()
    assert cli.main(["rate"]) == 0
    assert "No exchange rates saved" in capsys.readouterr().out

    assert cli.main(["rate", "eur", "0.84"]) == 0
    assert "Saved 1 EUR = 0.84 GBP" in capsys.readouterr().out

    assert cli.main(["rate"]) == 0
    assert "1 EUR = 0.84 GBP (current)" in capsys.readouterr().out
