"""Plans that became open positions. All synthetic."""

import json
from datetime import datetime, timezone

import pytest

from aria import account_repository as accounts
from aria import assistant, cli, positions, prompts
from aria import journal as journals
from aria.local import database
from aria.position_calculator import futures_entry
from aria.tools import ToolRunner

NOW = datetime(2026, 2, 10, 9, 0, tzinfo=timezone.utc)


class NoModel:
    model = "none"

    def chat(self, *args, **kwargs):
        raise AssertionError("The model should not be used here.")


def _accept(prompt=""):
    """Say yes to yes/no questions and press Enter on the rest."""
    return "y" if "/" in prompt and "]:" in prompt else ""


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "aria.db")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path)
    monkeypatch.setattr("builtins.input", _accept)
    database.initialize_database("personal")


def _account(label="US"):
    return accounts.create_account(
        account_size=10_000, risk_fraction=0.01, leverage=1, account_currency="USD",
        user_name="Sam", kind="live", label=label, max_margin_fraction=0.5,
    )


def _plan(account, direction="long", symbol="MES", minute=0, margin=2000):
    stop, target = (6843, 6864) if direction == "long" else (6857, 6836)
    data, _ = futures_entry(
        account, entry=6850, stop=stop, target=target, contract_multiplier=5,
        tick_size=0.25, quote_currency="USD", quote_to_account_rate=1,
        initial_margin_quote=margin, instrument=symbol,
    )
    path = journals.create_journal(data, now=NOW.replace(minute=minute), account=account)
    return json.loads(path.read_text())["trade_id"]


def _status(trade_id):
    return journals.load_journal(trade_id)["execution"]["status"]


def _say(account, text):
    return assistant.Conversation(NoModel(), ToolRunner(account["account_key"])).send(text)


def test_a_plan_goes_live_from_chat(folder):
    account = _account()
    trade = _plan(account)

    assert _say(account, f"go live {trade} at 09:05") == f"Trade {trade} is now live."

    execution = journals.load_journal(trade)["execution"]
    assert (execution["status"], execution["quantity"]) == ("live", 2)
    assert execution["opened_at"].endswith("T09:05Z")
    assert journals.planned_journals() == []


@pytest.mark.parametrize("text", ["go live", "move the plan to live", "make {} live"])
def test_other_ways_of_saying_it(folder, text):
    account = _account()
    trade = _plan(account)

    _say(account, text.format(trade))

    assert _status(trade) == "live"


def test_long_and_short_on_one_instrument_cannot_both_be_live(folder):
    account = _account()
    long, short = _plan(account), _plan(account, "short", minute=1)
    journals.go_live(long, opened_at=NOW)

    reply = _say(account, f"go live {short}")

    assert "already have a live long MES" in reply
    assert _status(short) == "planned"


def test_the_rule_only_covers_live_positions_in_one_account(folder):
    us, other = _account(), _account("EU")
    journals.go_live(_plan(us, margin=500), opened_at=NOW)

    # Another direction can still be planned, and closed without ever going live.
    short = _plan(us, "short", minute=1, margin=500)
    journals.close_journal(
        short, actual_entry=6850, exit_price=6840, quantity=1, opened_at=NOW, closed_at=NOW
    )
    journals.go_live(_plan(us, minute=2, margin=500), opened_at=NOW)  # same direction
    journals.go_live(_plan(us, "short", "NQ", minute=3, margin=500), opened_at=NOW)  # other instrument
    journals.go_live(_plan(other, "short", minute=4), opened_at=NOW)  # other account

    assert len(journals.live_journals()) == 4


def test_closing_takes_the_live_position_and_asks_only_what_is_new(folder, monkeypatch):
    monkeypatch.setattr(journals, "now", lambda: NOW.replace(hour=12))
    account = _account()
    live = _plan(account)
    _plan(account, "short", minute=1)  # a waiting plan mustn't get in the way
    journals.go_live(live, opened_at=NOW)
    runner = ToolRunner(account["account_key"])
    runner.record_user_message("Closed at 6860 at 09:30, got in at 6850")
    # No final thoughts, the four review questions skipped, then yes to saving.
    answers = iter(["", "", "", "", "", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers, "n"))

    # The model guesses the size and repeats the only time as the opening time.
    result = json.loads(runner.run("close_trade", {
        "opening_price": 6850, "closing_price": 6860, "contracts": 7,
        "opening_time": "09:30", "closing_time": "09:30",
    }))

    assert result["trade_id"] == live
    execution = journals.load_journal(live)["execution"]
    assert execution["quantity"] == 2
    assert execution["opened_at"].endswith("T09:00Z")


def test_a_live_trade_cannot_be_deleted_or_skipped(folder):
    account = _account()
    trade = _plan(account)
    journals.go_live(trade, opened_at=NOW)

    with pytest.raises(journals.JournalStateError):
        journals.mark_not_taken(trade)
    with pytest.raises(journals.JournalStateError):
        prompts.confirm_journal_deletion(trade)


def test_the_command_line_can_open_and_close_one(folder, monkeypatch):
    account = _account()
    trade = _plan(account)

    assert cli.main(["live", trade, "--opened", "2026-02-10 09:05"]) == 0
    answers = iter(["", "y", "", "", "", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers, ""))
    assert cli.main([
        "close", "--exit", "6860", "--pnl", "100",
        "--closed", "2026-02-10 09:30",
    ]) == 0

    assert _status(trade) == "closed"


@pytest.mark.parametrize(("answer", "status"), [("", "planned"), ("y", "live")])
def test_going_over_the_margin_cap_warns_first(folder, monkeypatch, capsys, answer, status):
    # 10,000 at 50% allows 5,000 of margin. Two positions of 4,000 pass it.
    account = _account()
    journals.go_live(_plan(account, margin=2000), opened_at=NOW)
    second = _plan(account, symbol="NQ", minute=1, margin=2000)
    asked = []
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt="": asked.append(prompt) or (answer if "[y/N]" in prompt else ""),
    )

    _say(account, f"go live {second}")

    assert "8,000.00 USD" in capsys.readouterr().out
    assert "Over your margin cap" in asked[-1] and "[y/N]" in asked[-1]
    assert _status(second) == status


def test_within_the_cap_there_is_no_warning(folder):
    account = _account()
    journals.go_live(_plan(account, margin=1000), opened_at=NOW)

    assert journals.margin_warning(account, 3000) is None
    assert "over your 50% cap" in journals.margin_warning(account, 3000.01)


def test_planning_warns_when_live_positions_use_the_margin(folder, capsys):
    account = _account()
    journals.go_live(_plan(account, margin=2000), opened_at=NOW)
    args = ["plan", "NQ", "--no-journal", "--entry", "6850", "--stop", "6843",
            "--target", "6864"]
    from aria import instrument_repository as instruments

    instruments.save_futures_instrument(
        symbol="NQ", name="NQ", quote_currency="USD", contract_multiplier=5,
        tick_size=0.25, initial_margin=2000, initial_margin_currency="USD",
    )

    assert cli.main(args) == 0
    assert "WARNING: margin would be 8,000.00 USD" in capsys.readouterr().out


def test_the_actual_size_price_and_time_are_recorded(folder, monkeypatch):
    account = _account()
    trade = _plan(account)  # 2 contracts at 6850
    answers = iter(["1", "6851.25", "09:07", "y"])
    asked = []
    monkeypatch.setattr(
        "builtins.input", lambda prompt="": asked.append(prompt) or next(answers)
    )

    _say(account, f"go live {trade}")

    assert "Contracts opened [2]" in asked[0] and "Opening price [6850]" in asked[1]
    execution = journals.load_journal(trade)["execution"]
    assert (execution["quantity"], execution["actual_entry"]) == (1, 6851.25)
    assert execution["opened_at"].endswith("T09:07Z")
    assert journals.live_margin(account["account_key"]) == 2000


def test_closing_in_chat_keeps_the_recorded_opening_price(folder, monkeypatch):
    monkeypatch.setattr(journals, "now", lambda: NOW.replace(hour=12))
    account = _account()
    live = _plan(account)
    journals.go_live(live, opened_at=NOW, quantity=1, actual_entry=6851)
    runner = ToolRunner(account["account_key"])
    runner.record_user_message("Closed at 6860 at 09:30")
    answers = iter(["", "", "", "", "", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers, "n"))

    # The model repeats the closing price as the opening price.
    runner.run("close_trade", {
        "opening_price": 6860, "closing_price": 6860, "contracts": 1,
        "opening_time": "09:30", "closing_time": "09:30",
    })

    execution = journals.load_journal(live)["execution"]
    assert (execution["status"], execution["actual_entry"]) == ("closed", 6851)


@pytest.mark.parametrize(
    "question",
    ["live positions?", "can you show me live positions", "aria live", "open positions",
     "what are my live trades?", "do I have any positions?", "show me my open plans"],
)
def test_every_live_position_is_listed_from_the_journals(folder, question):
    account = _account()
    first, second = _plan(account), _plan(account, symbol="NQ", minute=1)
    journals.go_live(first, opened_at=NOW, quantity=1, actual_entry=6851)
    journals.go_live(second, opened_at=NOW)

    reply = _say(account, question)

    assert "Live positions: 2" in reply
    assert f"{first}  MES long, 1 contract(s), entry 6851" in reply
    assert f"{second}  NQ long, 2 contract(s)" in reply


@pytest.mark.parametrize("question", ["can you show me postion {}", "show position {}", "{}"])
def test_one_position_is_shown_by_its_id(folder, question):
    account = _account()
    trade = _plan(account)
    _plan(account, symbol="NQ", minute=1)

    reply = _say(account, question.format(trade))

    assert reply.startswith(f"Open plan: {trade}  MES long")
    assert "NQ" not in reply


def test_another_accounts_trade_is_not_shown(folder):
    us, other = _account(), _account("EU")
    trade = _plan(other)

    assert "another account" in _say(us, f"show position {trade}")


def test_a_position_the_balance_cannot_cover_is_blocked(folder, monkeypatch):
    # 10,000 balance, 8,000 held. Even one more contract at 4,000 doesn't fit.
    account = _account()
    held = _plan(account, margin=2000)
    journals.go_live(held, opened_at=NOW, quantity=4)
    blocked = _plan(account, symbol="NQ", minute=1, margin=2500)
    monkeypatch.setattr(
        "builtins.input", lambda prompt="": pytest.fail(f"Asked: {prompt}")
    )

    reply = _say(account, f"go live {blocked}")

    assert reply.startswith("BLOCKED") and "only 2,000.00 is free" in reply
    assert _status(blocked) == "planned"
    with pytest.raises(journals.JournalStateError, match="BLOCKED"):
        journals.go_live(blocked, opened_at=NOW, quantity=1)


def test_fewer_contracts_can_fit_and_a_corrected_balance_unblocks(folder, monkeypatch):
    account = _account()
    journals.go_live(_plan(account, margin=2000), opened_at=NOW, quantity=4)
    trade = _plan(account, symbol="NQ", minute=1, margin=1500)  # 2 need 3,000; 1 fits
    monkeypatch.setattr("builtins.input", _accept)  # Enter keeps the planned 2

    assert "BLOCKED" in _say(account, f"go live {trade}")

    accounts.update_account(account_key=account["account_key"], account_size=12_000)

    assert _say(account, f"go live {trade}") == f"Trade {trade} is now live."


@pytest.mark.parametrize(
    "text", ["back to plan {}", "move {} back to plan", "back to plan", "put {} back to plans"]
)
def test_a_live_position_can_go_back_to_plan_and_live_again(folder, text):
    account = _account()
    trade = _plan(account)
    journals.go_live(trade, opened_at=NOW, quantity=1, actual_entry=6851)

    assert _say(account, text.format(trade)) == f"Trade {trade} is a plan again."

    execution = journals.load_journal(trade)["execution"]
    assert execution["status"] == "planned"
    assert execution["quantity"] is execution["opened_at"] is execution["actual_entry"] is None
    assert journals.live_margin(account["account_key"]) == 0
    _say(account, f"go live {trade}")
    assert _status(trade) == "live"


def test_enter_leaves_a_live_account_position_alone(folder, monkeypatch):
    account = _account()
    trade = _plan(account)
    journals.go_live(trade, opened_at=NOW)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")

    assert _say(account, f"back to plan {trade}") == "Nothing was changed."
    assert _status(trade) == "live"


def test_only_a_live_position_can_go_back(folder):
    account = _account()
    trade = _plan(account)

    assert "not a live position" in _say(account, f"back to plan {trade}")
    assert cli.main(["back-to-plan", trade]) == 1


@pytest.mark.parametrize(
    "question",
    ["my live positions", "my live position", "live position", "positions", "and my open trades?",
     "ok, what positions do I have now", "what do I have open?"],
)
def test_short_ways_of_asking_never_reach_the_model(folder, question):
    account = _account()
    journals.go_live(_plan(account), opened_at=NOW)

    assert "Live positions: 1" in _say(account, question)


def test_a_made_up_position_from_the_model_is_replaced(folder):
    account = _account()
    journals.go_live(_plan(account), opened_at=NOW)

    class Inventing(NoModel):
        def chat(self, *args, **kwargs):
            return {"content": "You have 1 live position: GBPEUR (short, 2 contracts)."}

    conversation = assistant.Conversation(Inventing(), ToolRunner(account["account_key"]))
    reply = conversation.send("anything on?")

    assert "MES long" in reply and "GBPEUR" not in reply


@pytest.mark.parametrize(
    "text", ["close position", "can we close the position?", "close {}", "close NQ",
             "I want to close my trade {}"],
)
def test_closing_asks_the_user_for_everything(folder, monkeypatch, text):
    account = _account()
    trade = _plan(account, symbol="NQ", margin=500)
    journals.go_live(trade, opened_at=NOW, quantity=1, actual_entry=6851)
    asked = []

    def answer(prompt=""):
        asked.append(prompt)
        if "Closing price" in prompt:
            return "6860"
        if "[y/N]" in prompt:
            return "y"
        return ""

    monkeypatch.setattr("builtins.input", answer)

    assert _say(account, text.format(trade)) == "That's in your journal now."

    assert any("Closing price" in prompt for prompt in asked)
    journal = journals.load_journal(trade)
    assert journal["execution"]["status"] == "closed"
    assert (journal["execution"]["actual_entry"], journal["result"]["exit_price"]) == (6851, 6860)


def test_with_two_positions_closing_asks_which(folder, monkeypatch):
    account = _account()
    first, second = _plan(account, margin=500), _plan(account, symbol="NQ", minute=1, margin=500)
    journals.go_live(first, opened_at=NOW)
    journals.go_live(second, opened_at=NOW)
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "")

    assert _say(account, "close position") == "Nothing was changed."

    assert "Trade ID to close" in asked[0]
    assert len(journals.live_journals()) == 2


@pytest.mark.parametrize(
    ("said", "price", "expected"),
    [("22:52", 6843, "Which position?"), ("close NQ at 22:52", 6843, "What price did you close")],
)
def test_the_model_cannot_pick_the_position_or_the_price(folder, said, price, expected):
    account = _account()
    first, second = _plan(account, margin=500), _plan(account, symbol="NQ", minute=1, margin=500)
    journals.go_live(first, opened_at=NOW)
    journals.go_live(second, opened_at=NOW)
    runner = ToolRunner(account["account_key"])
    runner.record_user_message("entry 6850 stop 6843 target 6864")
    for text in ("hello", "how are you", said):
        runner.record_user_message(text)

    result = json.loads(runner.run("close_trade", {
        "trade_id": second, "closing_price": price, "closing_time": "22:52",
    }))

    assert result["ask_user"].startswith(expected)
    assert len(journals.live_journals()) == 2


@pytest.mark.parametrize(
    "request_text",
    ["calculate position for EURUSD", "plan position EURUSD", "open plan EURUSD", "plan position",
     "plan me a position for EURUSD", "can you plan a position", "plan me a position",
     "I want to open a position on MES", "open a new position", "position size for MES",
     "how big a position can I take on EURUSD", "new position EURUSD long",
     "can you help me with a position", "calculate my position"],
)
def test_asking_to_plan_is_not_asking_what_is_open(folder, request_text):
    account = _account()
    journals.go_live(_plan(account), opened_at=NOW)

    assert positions.answer(request_text, account["account_key"]) is None


@pytest.mark.parametrize(
    ("times", "saved"),
    [
        (["00:40", "2026-02-10 09:40"], "2026-02-10T09:40Z"),  # no date: asked again
        (["2026-02-12 09:00", "2026-02-11 08:00"], "2026-02-11T08:00Z"),  # future: refused
    ],
)
def test_a_trade_from_another_day_needs_a_real_date(folder, monkeypatch, times, saved):
    monkeypatch.setattr(journals, "now", lambda: NOW.replace(day=11))
    account = _account()
    trade = _plan(account)
    journals.go_live(trade, opened_at=NOW, actual_entry=6850)
    pending = list(times)

    def answer(prompt=""):
        if "Closing price" in prompt:
            return "6860"
        if "Closing time" in prompt:
            return pending.pop(0)
        return _accept(prompt)

    monkeypatch.setattr("builtins.input", answer)

    _say(account, f"close {trade}")

    assert not pending
    assert journals.load_journal(trade)["execution"]["closed_at"] == saved


def test_one_message_cannot_close_a_trade_from_another_day(folder):
    account = _account()
    trade = _plan(account)  # dated 10 February
    runner = ToolRunner(account["account_key"])
    runner.record_user_message("closed it. in at 6850 at 09:05, out at 6860 at 09:40, 2 contracts")

    result = json.loads(runner.run("close_trade", {
        "opening_price": 6850, "closing_price": 6860, "contracts": 2,
        "opening_time": "09:05", "closing_time": "09:40",
    }))

    assert f"close {trade}" in result["ask_user"]
    assert _status(trade) == "planned"
