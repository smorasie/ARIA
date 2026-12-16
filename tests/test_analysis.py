"""Statistics tests. Expected values are worked out by hand; all trades are synthetic."""

import json
from dataclasses import replace
from datetime import date, datetime, timezone

import pytest

from aria import account_repository as accounts
from aria import analysis, assistant, cli
from aria import journal as journals
from aria.local import database
from aria.position_calculator import futures_entry

TODAY = date(2026, 3, 15)
ACCOUNT = {"account_size": 10_000, "risk_fraction": 0.01, "account_currency": "GBP"}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db" / "aria.sqlite3")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path / "journals")
    database.initialize_database("personal")
    accounts.create_account(
        account_size=10_000, risk_fraction=0.01, leverage=1, account_currency="GBP",
        kind="paper", max_margin_fraction=0.5,
    )
    return tmp_path / "journals"


@pytest.fixture
def answers(monkeypatch):
    def install(*values):
        pending = list(values)

        def fake_input(prompt=""):
            if not pending:
                raise AssertionError(f"Unexpected question: {prompt}")
            return pending.pop(0)

        monkeypatch.setattr("builtins.input", fake_input)

    install()
    return install


def _trade(pnl, strategy="Breakout", hour=9, day=date(2026, 2, 10), r=None, symbol="TEST",
           account_type="paper", currency="GBP"):  # fmt: skip
    return analysis.Trade(
        trade_id="x",
        strategy=strategy,
        symbol=symbol,
        account_type=account_type,
        currency=currency,
        day=day,
        opened_at=datetime(day.year, day.month, day.day, hour, 0, tzinfo=timezone.utc),
        net_pnl=pnl,
        r_multiple=r,
    )


def _data(*trades):
    return analysis.JournalData(list(trades), [], [])


def _write_journal(minute=0, net=10.0, strategy="Breakout", status="closed", planned=True, quantity=5):
    # Risk 19.20 GBP per contract, 5 contracts planned: 96 GBP planned risk.
    data, _ = futures_entry(
        ACCOUNT, entry=20_000, stop=20_020, target=19_950, contract_multiplier=1, tick_size=1,
        quote_currency="EUR", quote_to_account_rate=0.8, initial_margin_quote=500,
        commission_round_turn_quote=2, slippage_ticks=2, instrument="TEST",
    )  # fmt: skip
    now = datetime(2026, 2, 10, 9, minute, tzinfo=timezone.utc)
    owner = accounts.retrieve_active_account()
    path = journals.create_journal(data, now=now, strategy=strategy, account=owner)
    journal = json.loads(path.read_text(encoding="utf-8"))
    journal["execution"]["status"] = status
    if status == "closed":
        journal["execution"]["quantity"] = quantity
        journal["execution"]["opened_at"] = f"2026-02-10T09:{minute:02d}Z"
        journal["result"]["net_pnl"] = net
    if not planned:
        journal["plan"]["risk"]["planned_risk_account_currency"] = None
    path.write_text(json.dumps(journal), encoding="utf-8")
    return path


def test_summary_matches_hand_calculation():
    # Wins 100, 50; losses -30, -20; one break-even. Total 100 over 5 trades.
    summary = analysis.summarize([_trade(100), _trade(50), _trade(-30), _trade(-20), _trade(0)])

    assert (summary.trades, summary.wins, summary.losses, summary.breakeven) == (5, 2, 2, 1)
    assert summary.total == 100
    assert summary.average_win == 75
    assert summary.average_loss == -25
    assert summary.win_rate == 0.4
    assert summary.expectancy == 20
    # The standard formula gives the same: 0.4 * 75 + 0.4 * -25 = 20.
    assert summary.win_rate * summary.average_win + 0.4 * summary.average_loss == pytest.approx(20)


def test_only_wins_has_no_average_loss():
    summary = analysis.summarize([_trade(10)])

    assert summary.average_loss is None
    assert summary.win_rate == 1


def test_r_expectancy_only_uses_trades_with_a_planned_stop():
    summary = analysis.summarize([_trade(100, r=2.0), _trade(-50, r=-1.0), _trade(500)])

    assert summary.r_trades == 2
    assert summary.r_expectancy == 0.5


def test_groups_are_ranked_by_expectancy():
    trades = [_trade(10, "A"), _trade(30, "B"), _trade(50, "B"), _trade(-5, "C")]

    groups = analysis.group_trades(trades, lambda t: t.strategy)

    assert [(name, s.expectancy) for name, s in groups] == [("B", 40), ("A", 10), ("C", -5)]


def test_r_multiple_from_journal_uses_contracts_actually_traded(workspace):
    # Planned risk per contract 96 / 5 = 19.20 GBP. Traded 2: risk 38.40. Net -38.40 = -1R.
    _write_journal(net=-38.4, quantity=2)

    trade = analysis.load_journal_data().trades[0]

    assert trade.r_multiple == pytest.approx(-1)


def test_report_end_to_end_from_journal_files(workspace):
    # Net 192 on 96 risk = +2R; net -96 = -1R. Total 96, expectancy 48, expectancy 0.5R.
    _write_journal(minute=1, net=192.0, strategy="Breakout")
    _write_journal(minute=2, net=-96.0, strategy="Fade")

    report, count = analysis.build_report(analysis.load_journal_data(), home_currency="GBP")

    assert count == 2
    assert "Closed trades: 2 (1 win, 1 loss, 0 break-even)" in report
    assert "Net result: +96.00 GBP" in report
    assert "Win rate: 50%" in report
    assert "Average win: +192.00 GBP" in report
    assert "Average loss: -96.00 GBP" in report
    assert "Expectancy: +48.00 GBP per trade" in report
    assert "Expectancy in R: +0.50R (from 2 of 2 trades with a planned stop)" in report
    assert report.index("Breakout: 1 trade") < report.index("Fade: 1 trade")
    assert "09:00-09:59 UTC: 2 trades, 50% wins, +48.00 GBP per trade" in report


def test_plans_not_taken_and_still_open_are_not_counted(workspace):
    _write_journal(minute=1, net=10.0)
    _write_journal(minute=2, status="planned")
    _write_journal(minute=3, status="not_taken")

    report, count = analysis.build_report(analysis.load_journal_data())

    assert count == 1
    assert "Plans not counted: 1 not taken, 1 planned." in report


def test_trade_without_a_planned_stop_is_shown_honestly(workspace):
    _write_journal(net=10.0, planned=False)

    report, _ = analysis.build_report(analysis.load_journal_data())

    assert "Expectancy in R: not available" in report


def test_unreadable_journal_is_reported_and_not_guessed(workspace):
    _write_journal(minute=1, net=10.0)
    (workspace / "260210-0902-bad.json").write_text("{not json", encoding="utf-8")
    missing = _write_journal(minute=3, net=None)

    report, count = analysis.build_report(analysis.load_journal_data())

    assert count == 1
    assert "Could not read 260210-0902-bad.json" in report
    assert f"Could not read {missing.name}: it has no net P&L" in report


def test_journal_whose_id_does_not_match_its_file_name_is_reported(workspace):
    path = _write_journal(minute=1, net=10.0)
    renamed = path.with_name("260210-1342-test.json")
    path.rename(renamed)

    data = analysis.load_journal_data()

    assert data.trades == []
    assert data.problems == [
        "260210-1342-test.json: trade_id 260210-0901 does not match the file name"
    ]


def test_backup_folder_and_other_files_are_ignored(workspace):
    _write_journal(net=10.0)
    backup = workspace / "backup-1"
    backup.mkdir()
    (backup / "260101-0000-test.json").write_text("{}", encoding="utf-8")
    (workspace / "notes.json").write_text("{}", encoding="utf-8")

    data = analysis.load_journal_data()

    assert len(data.trades) == 1
    assert data.problems == []


def test_small_sample_warning_and_no_best_named():
    report, _ = analysis.build_report(_data(*[_trade(10) for _ in range(4)]))

    assert "4 trades is a small sample" in report
    assert "Too few trades to name a best strategy and time" in report
    assert "Highest expectancy with" not in report


def test_best_needs_enough_trades_in_a_group():
    # One lucky trade at 14:00 must not beat 5 solid trades at 09:00.
    trades = [_trade(10, "Steady", hour=9) for _ in range(5)] + [_trade(900, "Lucky", hour=14)]

    report, _ = analysis.build_report(_data(*trades))

    assert (
        "Highest expectancy with at least 5 trades: Steady, 09:00-09:59 UTC "
        "(+10.00 GBP per trade over 5 trades)." in report
    )


def test_no_small_sample_warning_at_thirty_trades():
    report, _ = analysis.build_report(_data(*[_trade(10) for _ in range(30)]))

    assert "small sample" not in report


def test_each_account_is_reported_on_its_own():
    paper = replace(_trade(10), account_id="p")
    live = replace(_trade(20), account_id="l")

    report, count = analysis.build_report(_data(paper, live).for_account("p"), account_name="PAPER · Main")

    assert count == 1
    assert "Performance: PAPER · Main, All trades" in report
    assert "Net result: +10.00" in report


def test_other_currencies_are_left_out_not_added_together():
    data = _data(_trade(10, currency="GBP"), _trade(1000, currency="USD"))

    report, count = analysis.build_report(data, home_currency="GBP")

    assert count == 1
    assert "Net result: +10.00 GBP" in report
    assert "Left out: 1 trade in another currency." in report


def test_period_filters_trades():
    data = _data(_trade(10, day=date(2026, 1, 31)), _trade(20, day=date(2026, 2, 1)),
                 _trade(40, day=date(2026, 2, 28)), _trade(80, day=date(2026, 3, 1)))  # fmt: skip

    report, count = analysis.build_report(data, analysis.month_period(2026, 2))

    assert count == 2
    assert "Performance: February 2026" in report
    assert "Net result: +60.00" in report


def test_empty_report():
    report, count = analysis.build_report(_data(), analysis.ALL_TIME)

    assert count == 0
    assert "No closed trades" in report


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("how did I do last month", date(2026, 2, 1), date(2026, 2, 28)),
        ("this month so far", date(2026, 3, 1), TODAY),
        ("over the last week", date(2026, 3, 9), TODAY),
        ("in the last 30 days", date(2026, 2, 14), TODAY),
        ("today", TODAY, TODAY),
        ("in November", date(2025, 11, 1), date(2025, 11, 30)),  # most recent November
        ("in February", date(2026, 2, 1), date(2026, 2, 28)),
        ("December 2024", date(2024, 12, 1), date(2024, 12, 31)),
        ("what's my expectancy", None, None),
        (None, None, None),
    ],
)
def test_period_from_text(text, start, end):
    period = analysis.period_from_text(text, TODAY)

    assert (period.start, period.end) == (start, end)


def test_last_month_crosses_a_year():
    period = analysis.last_month(date(2026, 1, 10))

    assert (period.start, period.end) == (date(2025, 12, 1), date(2025, 12, 31))


# ------------------------------------------------------------------- not taken


def test_mark_not_taken_keeps_the_reason_and_cannot_then_be_closed(workspace):
    path = _write_journal(status="planned")

    journal = journals.mark_not_taken("260210-0900", "Spread too wide")

    assert journal["execution"]["status"] == "not_taken"
    assert journal["review"]["trader_notes"] == ["Spread too wide"]
    assert json.loads(path.read_text(encoding="utf-8")) == journal
    assert journals.planned_journals() == []
    with pytest.raises(journals.JournalStateError, match="not_taken"):
        journals.close_journal(
            "260210-0900", actual_entry=1, exit_price=2, quantity=1,
            opened_at=datetime(2026, 2, 10, tzinfo=timezone.utc),
            closed_at=datetime(2026, 2, 10, tzinfo=timezone.utc),
        )  # fmt: skip


def test_closed_trade_cannot_be_marked_not_taken(workspace):
    path = _write_journal(status="closed", net=10.0)
    original = path.read_bytes()

    with pytest.raises(journals.JournalStateError, match="closed"):
        journals.mark_not_taken("260210-0900")

    assert path.read_bytes() == original


def test_skip_command(workspace, answers, capsys):
    _write_journal(status="planned")

    assert cli.main(["skip", "--reason", "Changed my mind"]) == 0

    assert "marked as not taken" in capsys.readouterr().out
    assert journals.load_journal("260210-0900")["review"]["trader_notes"] == ["Changed my mind"]


def test_stats_command(workspace, answers, capsys):
    _write_journal(net=10.0)

    assert cli.main(["stats", "--month", "2026-02"]) == 0
    assert "Performance: PAPER · Main, February 2026" in capsys.readouterr().out

    assert cli.main(["stats", "--month", "2026-01"]) == 0
    assert "No closed trades" in capsys.readouterr().out

    assert cli.main(["stats", "--month", "soon"]) == 1
    assert "YYYY-MM" in capsys.readouterr().err


# ------------------------------------------------------------------------ chat


class NoModel:
    """Any call fails, proving Python answered."""

    def chat(self, *_args, **_kwargs):
        raise AssertionError("The model should not be used here.")


@pytest.mark.parametrize(
    "text",
    [
        "what's my expectancy?",
        "What is my win rate",
        "how am I doing?",
        "show my stats for last month",
        "what was my profit in November?",
    ],
)
def test_performance_questions_are_answered_by_python(workspace, capsys, text):
    _write_journal(net=10.0)

    reply = assistant.Conversation(NoModel()).send(text)

    assert reply == "Those figures are calculated directly from your journals."
    assert "Performance:" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("text", "sections"),
    [
        ("look at last month, which strategy worked best and when?", ["Winning strategy", "Time of day"]),
        ("which strategy works best for me", ["Winning strategy"]),
    ],
)
def test_which_is_best_is_answered_by_insights(workspace, capsys, text, sections):
    _write_journal(net=10.0)

    reply = assistant.Conversation(NoModel()).send(text)

    assert "worked out by Python" in reply
    shown = capsys.readouterr().out
    if "last month" in text:
        # The month is still honoured: this journal may fall outside it.
        assert analysis.period_from_text(text).label in shown
    if "No closed trades in this period" not in shown:
        assert all(section in shown for section in sections)


def test_chat_uses_the_period_asked_for(workspace, capsys):
    _write_journal(net=10.0)

    assistant.Conversation(NoModel()).send("what's my expectancy in February 2026?")
    assert "Net result: +10.00 GBP" in capsys.readouterr().out

    assistant.Conversation(NoModel()).send("what's my expectancy in March 2026?")
    assert "No closed trades" in capsys.readouterr().out


@pytest.mark.parametrize(
    "text",
    [
        "I decided not to take it, spread too wide",
        "I didn't take that trade",
        "not taking this one",
        "I skipped that trade",
        "passed on it in the end",
    ],
)
def test_not_taken_statements_are_handled_by_python(workspace, answers, text):
    _write_journal(status="planned")
    answers("y")

    reply = assistant.Conversation(NoModel()).send(text)

    assert "won't count" in reply
    journal = journals.load_journal("260210-0900")
    assert journal["execution"]["status"] == "not_taken"
    assert journal["review"]["trader_notes"] == [text]


def test_declining_keeps_the_plan_open(workspace, answers):
    _write_journal(status="planned")
    answers("n")

    reply = assistant.Conversation(NoModel()).send("I didn't take that trade")

    assert "left that as it was" in reply
    assert journals.load_journal("260210-0900")["execution"]["status"] == "planned"


def test_several_plans_asks_which_one(workspace, answers):
    _write_journal(minute=1, status="planned")
    _write_journal(minute=2, status="planned")

    reply = assistant.Conversation(NoModel()).send("I didn't take that trade")

    assert "260210-0901, 260210-0902" in reply


def test_naming_the_trade_works_when_there_are_several(workspace, answers):
    _write_journal(minute=1, status="planned")
    _write_journal(minute=2, status="planned")
    answers("y")

    assistant.Conversation(NoModel()).send("I skipped 260210-0902")

    assert journals.load_journal("260210-0902")["execution"]["status"] == "not_taken"
    assert journals.load_journal("260210-0901")["execution"]["status"] == "planned"


@pytest.mark.parametrize(
    "text",
    ["did I take that trade?", "I skipped lunch", "I took it", "what if I didn't take it"],
)
def test_other_messages_are_not_treated_as_not_taken(workspace, answers, text):
    _write_journal(status="planned")

    class Reply:
        def chat(self, *_args, **_kwargs):
            return {"content": "OK"}

    assert assistant.Conversation(Reply()).send(text) == "OK"
    assert journals.load_journal("260210-0900")["execution"]["status"] == "planned"
