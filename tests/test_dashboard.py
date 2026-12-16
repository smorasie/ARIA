"""The dashboard: periods, figures, the graph, chat, commands and the app. All synthetic."""

import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from textual.containers import VerticalScroll
from textual.widgets import Input, Static

from aria import account_repository as accounts
from aria import analysis, assistant, chats, cli, console, dashboard, periods, plot, rules
from aria import journal as journals
from aria.local import database
from aria.tools import ToolRunner
from aria.tui.app import AriaApp, Composer
from aria.tui.dashboard import DashboardScreen, GainsChart, PeriodDialog
from aria.tui.session import Question

TODAY = date(2026, 12, 15)
NOW = datetime(2026, 12, 15, 20, 0, tzinfo=timezone.utc)
ACCOUNT = {
    "account_key": "acct-test", "kind": "paper", "label": "Main", "account_currency": "GBP",
    "account_size": 10_100, "start_balance": 10_000,
}


def d(text):
    return date.fromisoformat(text) if text else None


# ---------------------------------------------------------------- periods


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("last 7 days", "2026-12-09", "2026-12-15"),
        ("10 days", "2026-12-06", "2026-12-15"),
        ("2w", "2026-12-02", "2026-12-15"),
        ("last two weeks", "2026-12-02", "2026-12-15"),
        ("a fortnight", "2026-12-02", "2026-12-15"),
        ("1 months", "2026-11-16", "2026-12-15"),
        ("3moths", "2026-09-16", "2026-12-15"),
        ("half a year", "2026-06-16", "2026-12-15"),
        ("1 year", "2025-12-16", "2026-12-15"),
        ("last month", "2026-11-01", "2026-11-30"),
        ("this week", "2026-12-14", "2026-12-15"),
        ("this year", "2026-01-01", "2026-12-15"),
        ("last quarter", "2026-07-01", "2026-09-30"),
        ("yesterday", "2026-12-14", "2026-12-14"),
        ("14/12/26", "2026-12-14", "2026-12-14"),
        ("Dec 14, 2026", "2026-12-14", "2026-12-14"),
        ("since 1 Dec", "2026-12-01", "2026-12-15"),
        ("since monday", "2026-12-14", "2026-12-15"),
        ("1 to 14 Dec", "2026-12-01", "2026-12-14"),
        ("dec 1-14", "2026-12-01", "2026-12-14"),
        ("20 oct to 10 nov", "2026-10-20", "2026-11-10"),
        ("20 dec to 10 jan", "2025-12-20", "2026-01-10"),
        ("October to November", "2026-10-01", "2026-11-30"),
        ("2026-12-01 to 2026-12-14", "2026-12-01", "2026-12-14"),
        ("November", "2026-11-01", "2026-11-30"),
        ("last december", "2025-12-01", "2025-12-31"),
        ("2025", "2025-01-01", "2025-12-31"),
        ("until 14 dec", None, "2026-12-14"),
        ("all", None, None),
        ("from the earliest date", None, None),
    ],
)
def test_any_period_can_be_typed(text, start, end):
    period = periods.parse(text, TODAY)

    assert (period.start, period.end) == (d(start), d(end))


@pytest.mark.parametrize(
    "text",
    ["banana", "month", "31 nov", "31/11", "0 days", "14 dec to 1 dec", "99999 days", "9999 years",
     "last 999999999999999999999 days", "2 weeks and 3 days"],
)
def test_a_period_that_cannot_be_read_is_never_all_trades(text):
    with pytest.raises(ValueError):
        periods.parse(text, TODAY)


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("how did I do in the last 2 weeks", "2026-12-02", "2026-12-15"),
        ("stats for the past 3 months", "2026-09-16", "2026-12-15"),
        ("p&l 1-14 dec", "2026-12-01", "2026-12-14"),
        ("what did I do on 1 december", "2026-12-01", "2026-12-01"),
        ("may I see my stats", None, None),
        ("stats for may", "2026-05-01", "2026-05-31"),
        ("trades from 25000 to 25100", None, None),
        ("is 2:1 or 1/2 size better", None, None),
    ],
)
def test_periods_are_found_in_a_sentence(text, start, end):
    period = periods.find(text, TODAY)

    assert (period.start, period.end) == (d(start), d(end))


def test_a_month_ago_at_a_months_end():
    assert periods.last_months(1, date(2026, 3, 31)).start == date(2026, 3, 1)
    assert periods.last_months(1, date(2026, 1, 15)).start == date(2025, 12, 16)


def test_every_preset_reads():
    assert [periods.parse(words, TODAY).start for _, _, words in periods.PRESETS][-1] is None


# ---------------------------------------------------------------- figures


def record(when, net, *, closed=True, currency="GBP", number="", account="acct-test", **execution):
    opened = datetime.fromisoformat(when).replace(tzinfo=timezone.utc)
    times = {}
    if closed:
        times = {
            "opened_at": opened.strftime("%Y-%m-%dT%H:%MZ"),
            "closed_at": (opened + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%MZ"),
        }
    return {
        "trade_id": opened.strftime("%y%m%d-%H%M") + number,
        "metadata": {"date": opened.date().isoformat(), "account_id": account},
        "instrument": {"symbol": "TEST", "account_currency": currency},
        "plan": {"direction": "long", "stop": {"price": None}},
        "execution": {"status": "closed", "quantity": 1, **times, **execution},
        "result": {"net_pnl": net},
    }


def view(*records, period="all", found_rules=(), account=ACCOUNT, now=NOW):
    trades = [analysis._trade_from_journal(item) for item in records]
    data = analysis.JournalData(trades, [], [], list(records))
    return dashboard.build(
        data, account, periods.parse(period, now.date()), list(found_rules), now
    )


def test_gains_run_from_zero_in_the_order_trades_closed():
    made = view(
        record("2026-12-03T10:00", -50), record("2026-12-01T10:00", 100), record("2026-12-02T10:00", 50)
    )

    assert [point.running for point in made.points] == [100, 150, 100]
    assert (made.total, made.drawdown, made.profit_factor) == (100, 50, 3)
    assert made.difference is None  # 10,000 to 10,100 is what the journals say


def test_all_starts_from_the_earliest_trade():
    made = view(record("2026-10-15T05:06", 10), record("2026-12-01T10:00", 10))

    assert (made.first, made.last) == (date(2026, 10, 15), TODAY)


def test_a_long_period_does_not_start_before_the_first_trade():
    made = view(record("2026-12-07T10:00", 100), period="1 year")

    assert made.first == date(2026, 12, 7)


def test_a_period_counts_only_its_own_trades_and_restarts_at_zero():
    made = view(record("2026-11-01T10:00", 500), record("2026-12-14T10:00", -20), period="7 days")

    assert [point.running for point in made.points] == [-20]
    assert made.first == date(2026, 12, 9)
    assert made.difference is None  # only all trades can be compared with the balance


def test_a_fall_from_zero_is_a_fall():
    assert view(record("2026-12-01T10:00", -80)).drawdown == 80


def test_no_losses_has_no_profit_factor():
    made = view(record("2026-12-01T10:00", 80))

    assert ("Profit factor", "no losses", "") in dashboard.summary_rows(made)


def test_an_overnight_trade_counts_when_opened_and_is_drawn_inside_the_period():
    made = view(record("2026-12-14T23:55", 30), period="yesterday")

    assert made.total == 30
    assert made.left <= made.points[0].at <= made.right


def test_untimed_trades_are_placed_by_id_and_said():
    made = view(record("2026-12-01T11:00", 5, closed=False), record("2026-12-01T09:00", 7, closed=False))

    assert [point.trade.net_pnl for point in made.points] == [7, 5]
    assert made.untimed == 2 and any("no closing time" in note for note in dashboard.notes(made))


def test_older_time_fields_are_read():
    old = record(
        "2026-12-01T09:00", 5, closed=False,
        entry_time="2026-12-01 09:02 UTC", exit_time="2026-12-01 09:30 UTC",
    )

    trade = analysis._trade_from_journal(old)

    assert (trade.opened_at.minute, trade.closed_at.minute) == (2, 30)


def test_another_currency_is_never_added():
    made = view(record("2026-12-01T10:00", 100), record("2026-12-02T10:00", 999, currency="EUR"))

    assert (made.total, made.other_currencies) == (100, 1)


def test_another_accounts_trades_are_never_added():
    made = view(record("2026-12-01T10:00", 100), record("2026-12-02T10:00", 999, account="acct-other"))

    assert made.total == 100


def test_a_gap_between_balance_and_journals_is_said():
    made = view(record("2026-12-01T10:00", -300))

    assert made.difference == 400
    assert "400.00 gap" in dashboard.notes(made)[0]


def test_no_start_balance_means_no_gap():
    assert view(record("2026-12-01T10:00", 5), account=ACCOUNT | {"start_balance": None}).difference is None


def test_rules_look_at_history_outside_the_period():
    rule = rules.Rule(1, "all", "trades_week", {"limit": 1}, "warn", True, "", "")

    made = view(
        record("2026-12-14T09:00", 5), record("2026-12-15T09:00", 5), period="today", found_rules=[rule]
    )

    assert made.broken == {"261215-0900"}
    assert ("Rules broken", "1 of 1", dashboard.DOWN) in dashboard.summary_rows(made)


def test_unchecked_rules_never_read_as_none_broken():
    rule = rules.Rule(1, "all", "custom", {"text": "Wait"}, "warn", True, "", "")

    made = view(record("2026-12-01T10:00", 5), found_rules=[rule])

    assert ("Rules", "can't check 1", "") in dashboard.summary_rows(made)


def test_an_empty_period_says_where_the_trades_are():
    made = view(record("2026-10-15T10:00", 5), period="today")

    assert not made.points and "15 Oct 2026" in dashboard.as_text(made)


def test_an_account_without_trades():
    assert "No closed trades in this account yet." in dashboard.as_text(view())


# ---------------------------------------------------------------- graph


def drawn(values, width=70, height=16, cursor=None):
    left = datetime(2026, 12, 1, tzinfo=timezone.utc)
    times = [left + timedelta(days=number + 1) for number in range(len(values))]
    return plot.draw(times, values, left, left + timedelta(days=len(values) + 1), width, height, cursor=cursor)


@pytest.mark.parametrize("values", [[0.0], [0.01], [-0.5, 0.2], [1e9, -1e9], [1e30], [7] * 5000])
@pytest.mark.parametrize("size", [(20, 5), (41, 9), (160, 50)])
def test_the_graph_always_fits(values, size):
    width, height = size
    made = drawn(values, width, height)

    assert len(made.rows) == height
    assert all(len(row) == width for row in made.rows)


@pytest.mark.parametrize(("value", "tone"), [(100, plot.GAIN), (-100, plot.LOSS)])
def test_gain_is_above_zero_and_loss_below(value, tone):
    made = drawn([value])
    zero = next(number for number, row in enumerate(made.lines()) if row.lstrip().startswith("0"))
    end = next(number for number, row in enumerate(made.lines()) if "●" in row)

    assert (end < zero) is (value > 0)
    assert tone in {cell.tone for cell in made.rows[end]}


def test_the_end_is_labelled_and_the_cursor_marks_a_trade():
    made = drawn([100, 250], cursor=0)

    assert any("● +250" in line for line in made.lines())
    assert any("◆" in line for line in made.lines())
    assert made.nearest(made.columns[1]) == 1


def test_a_typed_range_says_its_dates_once():
    trades = record("2026-12-03T10:00", 5), record("2026-12-10T10:00", 5)

    inside = view(*trades, period="5 to 14 dec")
    before = view(*trades, period="1 to 14 dec")

    assert dashboard.heading(inside) == "5 Dec to 14 Dec 2026"
    assert dashboard.heading(before) == "1 Dec to 14 Dec 2026 · from the first trade, 3 Dec"


@pytest.mark.parametrize(
    ("now", "start"),
    [("2026-12-15T23:59:59", "2026-12-09"), ("2026-12-16T00:00:01", "2026-12-10"),
     ("2027-01-01T00:00:01", "2026-12-26")],
)
def test_the_last_7_days_move_at_midnight_utc(now, start):
    moment = datetime.fromisoformat(now).replace(tzinfo=timezone.utc)

    made = view(record("2026-12-01T10:00", 5), record("2026-12-28T10:00", 5), period="last 7 days", now=moment)

    assert made.period.start == d(start)
    assert all(point.trade.day >= d(start) for point in made.points)


def test_todays_line_stops_now():
    made = view(record("2026-12-15T09:00", 5), period="today")

    assert made.right == NOW


# ---------------------------------------------------------------- asking for it


FOUND = [
    {"account_key": "u", "kind": "live", "label": "US"},
    {"account_key": "t", "kind": "live", "label": "TWR"},
    {"account_key": "m", "kind": "paper", "label": "Main"},
]


@pytest.mark.parametrize(
    ("text", "key", "period"),
    [
        ("dashboard", None, None),
        ("show my dashboard please", None, None),
        ("show my dashboard for the last 2 weeks", None, "last 2 weeks"),
        ("TWR dashboard last month", "t", "last month"),
        ("show me the paper dashboard", "m", None),
        ("p&l chart this month", None, "this month"),
        ("show me a graph of my gains", None, None),
        ("show dashboard from 1 to 14 dec", None, "from 1 to 14 dec"),
        ("dashboard for fdx", None, "fdx"),
    ],
)
def test_dashboard_requests(text, key, period):
    request = dashboard.read_request(text, FOUND)

    assert (request.account and request.account["account_key"], request.period) == (key, period)


@pytest.mark.parametrize(
    "text",
    ["how am I doing", "the dashboard is broken", "what's the support on the chart",
     "add a rule: check the dashboard before trading", "delete my dashboard"],
)
def test_other_messages_do_not_open_it(text):
    assert dashboard.read_request(text, FOUND) is None


class NoModel:
    model = "none"

    def problem(self):
        return None

    def chat(self, *args, **kwargs):
        raise AssertionError("The model should not be used for the dashboard.")


class Answers(console.Console):
    def __init__(self, *values):
        self.values, self.shown = list(values), []

    def show(self, text):
        self.shown.append(str(text))

    def ask(self, question):
        if not self.values:
            raise AssertionError(f"Unexpected question: {question}")
        return self.values.pop(0)


@pytest.fixture
def world(tmp_path, monkeypatch):
    folder = tmp_path / "user"
    folder.mkdir()
    monkeypatch.setattr(database, "DB_PATH", folder / "aria.db")
    monkeypatch.setattr(journals, "JOURNAL_DIR", folder)
    monkeypatch.setattr(chats, "CHATS_DIR", folder / "chats")
    database.initialize_database("personal")
    made = {"folder": folder}
    today = datetime.now(timezone.utc).date()
    for number, (kind, label, net) in enumerate((("live", "US", 250), ("paper", "Main", -40))):
        account = accounts.create_account(
            account_size=10_000, start_balance=10_000, risk_fraction=0.01, leverage=1,
            account_currency="GBP", user_name="Sam", kind=kind, label=label, max_margin_fraction=0.5,
        )
        made[kind] = account
        for days, result in ((40, 1000), (2, net)):
            when = f"{today - timedelta(days=days)}T1{number}:00"
            item = record(when, result, account=account["account_key"])
            (folder / f"{item['trade_id']}-test.json").write_text(json.dumps(item))
    return made


def test_plain_chat_asks_which_period(world):
    screen = Answers("1")
    with console.use(screen):
        talk = assistant.Conversation(NoModel(), ToolRunner(world["live"]["account_key"]))
        reply = talk.send("show my dashboard")

    assert "Python" in reply
    assert "Gained +250.00 GBP" in "\n".join(screen.shown)


def test_plain_chat_takes_any_typed_period(world):
    screen = Answers("last 60 days")
    with console.use(screen):
        assistant.Conversation(NoModel(), ToolRunner(world["live"]["account_key"])).send("dashboard")

    assert "Gained +1,250.00 GBP" in "\n".join(screen.shown)


def test_plain_chat_does_not_show_another_account(world):
    screen = Answers()
    with console.use(screen):
        talk = assistant.Conversation(NoModel(), ToolRunner(world["live"]["account_key"]))
        reply = talk.send("show the Main dashboard today")

    assert "haven't shown it" in reply and not screen.shown


def test_command(world, capsys):
    assert cli.main(["dashboard", "last", "7", "days", "--account", "live-us"]) == 0

    out = capsys.readouterr().out
    assert "Gained +250.00 GBP" in out and "PAPER" not in out


def test_command_refuses_a_period_it_cannot_read(world, capsys):
    assert cli.main(["dashboard", "banana"]) == 1
    assert "can't read" in capsys.readouterr().err


# ---------------------------------------------------------------- app


def drive(world, script, size=(140, 40)):
    saved = chats.create_chat()
    saved.account_id = world["live"]["account_key"]
    chats.save_chat(saved)
    app = AriaApp(client=NoModel(), loading_seconds=0)

    async def run():
        async with app.run_test(size=size) as pilot:

            async def until(condition):
                for _ in range(300):
                    await pilot.pause(0.02)
                    if condition():
                        return
                raise AssertionError(f"Timed out on {app.screen}")

            await until(lambda: not app.starting and len(app.screen_stack) == 1)
            await script(app, pilot, until)

    asyncio.run(run())


async def opened(app, until):
    await until(
        lambda: isinstance(app.screen, DashboardScreen)
        and app.screen.view is not None
        and isinstance(app.focused, GainsChart)
    )
    return app.screen


def test_f5_opens_this_chats_account_from_its_first_trade(world):
    async def script(app, pilot, until):
        await pilot.press("f5")
        screen = await opened(app, until)
        assert screen.account_key == world["live"]["account_key"]
        assert screen.view.total == 1250
        await pilot.press("escape")
        await until(lambda: len(app.screen_stack) == 1)
        assert isinstance(app.focused, Composer)

    drive(world, script)


def test_number_keys_change_the_period(world):
    async def script(app, pilot, until):
        await pilot.press("f5")
        screen = await opened(app, until)
        for key, total in (("1", 250), ("4", 1250), ("3", 250), ("0", 1250)):
            await pilot.press(key)
            await until(lambda: screen.view.total == total)

    drive(world, script)


def test_any_period_is_typed_and_a_bad_one_is_explained(world):
    async def script(app, pilot, until):
        await pilot.press("f5")
        screen = await opened(app, until)
        await pilot.press("slash")
        await until(lambda: isinstance(app.screen, PeriodDialog) and isinstance(app.focused, Input))
        app.focused.value = "banana"
        await pilot.press("enter")
        error = app.screen.query_one("#period-error", Static)
        await until(lambda: "can't read" in str(error.render()))
        app.focused.value = "last 10 days"
        await pilot.press("enter")
        await until(lambda: app.screen is screen and screen.view.total == 250)

    drive(world, script)


def test_switching_account_here_does_not_move_the_chat(world):
    async def script(app, pilot, until):
        await pilot.press("f5")
        screen = await opened(app, until)
        await pilot.press("a")
        await until(lambda: screen.account_key == world["paper"]["account_key"])
        assert screen.view.total == 960
        assert app.sessions[app.active_id].chat.account_id == world["live"]["account_key"]

    drive(world, script)


def test_periods_and_accounts_can_be_clicked(world):
    async def script(app, pilot, until):
        await pilot.press("f5")
        screen = await opened(app, until)
        for selector, wanted in (("#dash-periods", "7 days"), ("#dash-accounts", "Main")):
            line = screen.query_one(selector, Static)
            column = str(line.render()).splitlines()[0].index(wanted) + 1
            await pilot.click(selector, offset=(column + line.styles.padding.left, 0))
            await pilot.pause()
        assert screen.spec == "last 7 days"
        await until(lambda: screen.account_key == world["paper"]["account_key"])

    drive(world, script)


def test_arrows_pick_out_a_trade_and_t_lists_them(world):
    async def script(app, pilot, until):
        await pilot.press("f5")
        screen = await opened(app, until)
        await pilot.press("left")
        readout = screen.query_one("#dash-readout", Static)
        await until(lambda: "+250.00" in str(readout.render()))
        await pilot.press("t")
        table = screen.query_one("#dash-table", VerticalScroll)
        await until(lambda: table.display and app.focused is table)
        assert "+1,250.00" in str(screen.query_one("#dash-trades", Static).render())

    drive(world, script)


def test_typing_it_opens_the_named_account_and_period(world):
    async def script(app, pilot, until):
        app.query_one(Composer).load_text("show my Main dashboard for the last 7 days")
        await pilot.press("enter")
        screen = await opened(app, until)
        assert screen.account_key == world["paper"]["account_key"]
        assert screen.view.total == -40
        assert app.screen_stack[0].query_one(Composer).text == ""

    drive(world, script)


def test_escape_leaves_a_waiting_question_alone(world):
    async def script(app, pilot, until):
        session = app.sessions[app.active_id]
        waiting = Question("Save? [y/N]")
        session.question = waiting
        await pilot.press("f5")
        await opened(app, until)
        await pilot.press("escape")
        await until(lambda: len(app.screen_stack) == 1)
        assert session.question is waiting
        session.question = None

    drive(world, script)


@pytest.mark.parametrize("size", [(160, 50), (100, 30), (80, 24), (64, 20)])
def test_the_graph_has_room_at_every_size(world, size):
    async def script(app, pilot, until):
        await pilot.press("f5")
        screen = await opened(app, until)
        await pilot.pause()
        width, height = screen.query_one(GainsChart).content_size
        assert width >= plot.MIN_WIDTH and height >= plot.MIN_HEIGHT

    drive(world, script, size)


def test_looking_at_it_changes_no_journal(world):
    before = {path.name: path.read_bytes() for path in world["folder"].glob("*.json")}

    async def script(app, pilot, until):
        await pilot.press("f5")
        await opened(app, until)
        await pilot.press("1", "a", "t", "escape")

    drive(world, script)
    assert {path.name: path.read_bytes() for path in world["folder"].glob("*.json")} == before
