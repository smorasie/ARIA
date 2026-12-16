"""Insights across accounts: luck, figures, questions, groups. All values are synthetic."""

import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from aria import account_repository as accounts
from aria import account_admin, analysis, assistant, chats, cli, console, journal_scan, luck
from aria import insight_questions as questions
from aria import insight_report, insights, periods, rules, strategy_groups
from aria import journal as journals
from aria.local import database
from aria.tools import ToolRunner
from aria.tui.app import AriaApp, Composer

START = datetime(2026, 3, 2, tzinfo=timezone.utc)  # a Monday
US = {"account_key": "us", "kind": "live", "label": "US", "account_currency": "GBP"}
TWR = {"account_key": "twr", "kind": "live", "label": "TWR", "account_currency": "GBP"}
MAIN = {"account_key": "main", "kind": "paper", "label": "Main", "account_currency": "GBP"}


def record(
    number, net, *, account="us", strategy="Pullback", hour=14, balance=10_000, risk=100,
    quantity=2, planned=2, stop=True, symbol="MES", name="Micro S&P", currency="GBP",
    minutes=10, timed=True, direction="long",
):
    opened = START + timedelta(days=number, hours=hour)
    times = {}
    if timed:
        times = {
            "opened_at": opened.strftime("%Y-%m-%dT%H:%MZ"),
            "closed_at": (opened + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%MZ"),
        }
    return {
        "trade_id": f"{opened:%y%m%d-%H%M}.{len(account) + ord(account[0])}",
        "metadata": {"date": opened.date().isoformat(), "account_id": account},
        "instrument": {"symbol": symbol, "name": name, "account_currency": currency},
        "plan": {
            "strategy": strategy,
            "direction": direction,
            "stop": {"price": 90 if stop else None},
            "risk": {
                "account_size": balance,
                "planned_position_size": planned,
                "planned_risk_account_currency": risk if stop else None,
                "max_risk_account_currency": 100,
            },
        },
        "execution": {"status": "closed", "quantity": quantity, **times},
        "result": {"net_pnl": net},
    }


def run(records, found=(US,), period=periods.ALL_TIME, found_rules=(), group_of=None):
    trades = [analysis._trade_from_journal(item) for item in records]
    data = analysis.JournalData(trades, [], [], list(records))
    return insights.build(data, list(found), period, list(found_rules), group_of=group_of)


def group(pool, dimension, label):
    return next(item for item in pool.groups[dimension] if item.label == label)


def said(report, topic=questions.OVERVIEW):
    return insight_report.as_text(report, (topic,))


# ------------------------------------------------------------------- luck


def test_luck_matches_counting_every_possible_shuffle():
    values = [5, 5, 5, 5, 5, 0, 0, 0, 0, 0]
    check = luck.Check(((tuple(range(5)), tuple(range(10))),))

    [answer] = luck.test(values, ["a"] * 10, [check])

    assert answer.chance == pytest.approx(2 / 252, abs=0.006)
    assert answer.higher


def test_a_better_account_is_not_a_pattern():
    # Every result in an account is the same, so only the account makes a difference.
    values = [100] * 8 + [-100] * 8
    first = (tuple(range(6)), tuple(range(8)))
    second = (tuple(range(8, 10)), tuple(range(8, 16)))

    [answer] = luck.test(values, ["a"] * 8 + ["b"] * 8, [luck.Check((first, second))])

    assert answer.chance is None


def test_more_checks_make_luck_more_likely():
    values = [3, 2, 2, 1, 2, -1, 1, -2, 0, 1, -1, -2]
    everyone = tuple(range(12))
    one = luck.Check(((everyone[:6], everyone),))
    others = [luck.Check(((everyone[k : k + 5], everyone),)) for k in range(1, 8)]

    alone = luck.test(values, ["a"] * 12, [one])[0].chance
    among = luck.test(values, ["a"] * 12, [one, *others])[0].chance

    assert among > alone


def test_the_same_journals_give_the_same_answer():
    check = luck.Check(((tuple(range(5)), tuple(range(12))),))
    values = [1, -1, 2, 0, 3, -2, 1, 1, -1, 0, 2, -3]

    assert luck.test(values, ["a"] * 12, [check]) == luck.test(values, ["a"] * 12, [check])


def test_shuffles_shrink_for_thousands_of_trades():
    assert luck.shuffles_for(45) == luck.MOST_SHUFFLES
    assert luck.shuffles_for(100_000) == luck.FEWEST_SHUFFLES


# --------------------------------------------------------------- accounts


def test_accounts_rank_by_r_not_by_money():
    big = [record(n, 150, balance=100_000, risk=1000) for n in range(5)]
    small = [record(n, 80, account="twr", balance=2000, risk=40) for n in range(5)]

    report = run(big + small, (US, TWR))

    assert report.ranked_by == insights.BY_R
    assert [score.account for score in report.scores] == [TWR, US]
    assert "LIVE · TWR is doing best" in said(report)


def test_return_ranks_when_an_account_has_no_stops():
    stopless = [record(n, 10, account="twr", stop=False) for n in range(5)]
    other = [record(n, 20) for n in range(5)]

    report = run(stopless + other, (US, TWR))

    assert report.ranked_by == insights.BY_PERCENT and report.scores[0].account == US
    assert "Ranked on return" in said(report)


def test_an_account_needs_five_trades_to_be_ranked():
    report = run([record(n, 10) for n in range(5)] + [record(0, 500, account="twr")], (US, TWR))

    assert report.ranked == 1 and report.scores[0].account == US
    assert "only one with enough trades" in said(report)


def test_return_ignores_money_paid_in_or_out():
    before = record(0, 1000, balance=10_000)
    after_a_withdrawal = record(1, -500, balance=5000)

    [score] = run([before, after_a_withdrawal]).scores

    assert score.percent_return == pytest.approx(-1.0)
    assert score.fall == pytest.approx(10.0)


def test_best_on_paper_also_names_the_best_live_account():
    paper = [record(n, 150, account="main") for n in range(5)]
    live = [record(n, 20) for n in range(5)]

    assert "best live account is LIVE · US" in said(run(paper + live, (US, MAIN)))


def test_a_losing_leader_is_not_called_the_best():
    report = run(
        [record(n, -10) for n in range(5)] + [record(n, -50, account="twr") for n in range(5)], (US, TWR)
    )

    text = said(report)
    assert "least bad" in text and "still losing" in text


def test_a_small_lead_is_not_proven():
    us = [record(n, net) for n, net in enumerate((200, -100, 200, -100, 50))]
    twr = [record(n, net, account="twr") for n, net in enumerate((200, -100, 100, -100, 50))]

    assert "Not proven" in said(run(us + twr, (US, TWR)), questions.ACCOUNTS)


# --------------------------------------------------------------- patterns


def test_paper_and_live_are_never_in_one_group():
    records = [record(n, 10) for n in range(5)] + [record(n, 10, account="main") for n in range(5)]

    live, paper = run(records, (US, MAIN)).pools

    assert (live.kind, paper.kind) == ("live", "paper")
    assert {sample.account["account_key"] for sample in live.samples} == {"us"}


def test_live_and_paper_together_count_as_two_chances_of_a_fluke():
    nets = (200, -100, 200, 120, 90, -100, -90, 100, -80, -100)
    live = [record(n, net, strategy="AB"[n // 5]) for n, net in enumerate(nets)]
    paper = [record(n, net, account="main", strategy="AB"[n // 5]) for n, net in enumerate(nets)]

    alone = group(run(live).pools[0], insights.STRATEGY, "A").chance
    both = group(run(live + paper, (US, MAIN)).pools[0], insights.STRATEGY, "A").chance

    assert both == pytest.approx(1 - (1 - alone) ** 2)


def test_a_strategy_used_by_one_account_alone_is_not_compared_with_the_others():
    us = [record(n, 100, strategy="Pullback") for n in range(8)]
    twr = [record(n, -100, account="twr", strategy="Scalping") for n in range(8)]

    [live] = run(us + twr, (US, TWR)).pools

    assert group(live, insights.STRATEGY, "Pullback").chance is None
    assert not live.standing_out()


def test_a_real_pattern_stands_out_and_holds_up():
    good = [record(n, 150 + n, strategy="Good", hour=9) for n in range(15)]
    bad = [record(n + 15, -80 - n, strategy="Bad", hour=14) for n in range(15)]

    report = run(good + bad)

    found = group(report.pools[0], insights.STRATEGY, "Good")
    assert found.stands_out and found.solid and found.higher
    assert "Good is winning, and it holds up" in said(report)


def test_a_perfect_split_of_few_trades_is_not_relied_on():
    good = [record(n, 150 + n, strategy="Good") for n in range(6)]
    bad = [record(n + 6, -80 - n, strategy="Bad") for n in range(6)]

    report = run(good + bad)

    found = group(report.pools[0], insights.STRATEGY, "Good")
    assert found.stands_out and not found.solid
    assert "too few trades to rely on" in said(report)


def test_a_leader_by_luck_is_called_unproven():
    results = (200, -100, 200, -100, 150, 150, -100, 200, -100, 100)
    records = [record(n, net, strategy="AB"[n // 5]) for n, net in enumerate(results)]

    assert "isn't proven" in said(run(records))


def test_losses_past_the_limit_are_named():
    records = [record(n, 100) for n in range(4)] + [record(4, -2000)]

    [pool] = run(records).pools
    found = group(pool, insights.STRATEGY, "Pullback")

    blown, capped = found.swung
    assert blown == 1
    assert capped == pytest.approx((4 - 1) / 5)  # capped at the limit, not left out
    assert "negative only because 1 loss went past the risk limit" in said(run(records))


def test_leaving_out_losses_cannot_clear_a_losing_group():
    # Without its two blown losses it would look like a winner. Capped, it still loses.
    records = [record(n, 20) for n in range(3)] + [record(n + 3, -120) for n in range(2)]

    [pool] = run(records).pools

    assert group(pool, insights.STRATEGY, "Pullback").swung is None


def test_groups_that_are_the_same_trades_are_said():
    morning = [record(n, 10 + n, strategy="Pullback", hour=9) for n in range(5)]
    afternoon = [record(n + 5, -5 - n, strategy="Breakthrough", hour=15) for n in range(5)]

    text = said(run(morning + afternoon))

    assert "can't be told apart" in text


def test_a_winner_resting_on_one_trade_is_said():
    records = [record(n, net) for n, net in enumerate((-20, -20, -20, -20, 100))]

    assert "Without its best trade" in said(run(records), questions.STRATEGY)


def test_spellings_of_a_strategy_are_one():
    records = [record(0, 1, strategy="Pullback"), record(1, 1, strategy="pullback!"), record(2, 1, strategy="Pullback")]

    [found] = run(records).pools[0].groups[insights.STRATEGY]

    assert (found.label, found.count) == ("Pullback", 3)


def test_a_contract_month_is_its_instrument():
    records = [
        record(0, 1, symbol="FDX", name="Micro DAX"),
        record(1, 1, symbol="FDXSZ2026", name="Micro DAX"),
        record(2, 1, symbol="FDXL", name="Big DAX"),
    ]

    groups = run(records).pools[0].groups[insights.INSTRUMENT]

    assert {found.label: found.count for found in groups} == {"FDX": 2, "FDXL": 1}


def test_trades_without_times_are_left_out_of_time_and_said():
    report = run([record(n, 10, timed=n > 1) for n in range(7)])

    assert report.pools[0].unknown[insights.HOUR] == 2
    assert "2 trades without an opening time left out" in said(report, questions.TIME)


def test_holding_losers_longer_is_said():
    winners = [record(n, 100, minutes=6) for n in range(3)]
    losers = [record(n + 3, -100, minutes=14) for n in range(3)]

    text = said(run(winners + losers), questions.HOLDING)

    assert "holds losers longer than winners" in text and "isn't a strategy by itself" in text


def test_the_costliest_habit_and_its_sum():
    records = [record(n, 100) for n in range(4)] + [record(4, -700)]

    text = said(run(records), questions.HABITS)

    assert "by 600.00 GBP" in text
    assert "+300.00 instead of -300.00" in text


def test_trading_over_the_plan_is_costed():
    [score] = run([record(0, -200, quantity=4, planned=2)]).scores

    assert [sample.extra_size for sample in score.over_plan] == [-100]


def test_rule_breaks_are_split_from_the_rest():
    rule = rules.Rule(1, "all", "contracts", {"limit": 2}, "warn", True, "", "")
    records = [record(0, -90, quantity=3, planned=3), record(1, 50)]

    text = said(run(records, found_rules=[rule]), questions.HABITS)

    assert "Broke your rules: 1, -90.00 GBP" in text


def test_the_period_limits_every_section():
    records = [record(n, 10) for n in range(10)]

    report = run(records, period=periods.Period("Two days", date(2026, 3, 2), date(2026, 3, 3)))

    assert report.scores[0].trades == 2 and len(report.pools[0].samples) == 2


def test_other_currencies_and_unassigned_are_left_out_and_said():
    records = [record(0, 10), record(1, 999, currency="EUR"), record(2, 999, account="nobody")]

    report = run(records)

    assert report.scores[0].total == 10
    assert (report.other_currencies, report.outside) == (1, 1)


def test_no_trades():
    assert "No closed trades in this period." in said(run([]))


def test_every_section_reads_with_awkward_data():
    records = [
        record(0, 0, strategy=None, direction=None, timed=False, stop=False, balance=None),
        record(1, -5, account="main", quantity=[1], planned=None, strategy="x" * 120),
    ]
    report = run(records, (US, MAIN))

    text = insight_report.as_text(report, questions.SECTIONS)

    assert "Can't rank yet" in text and "nan" not in text.split()


# -------------------------------------------------------------- questions


FOUND = [
    {"account_key": "u", "kind": "live", "label": "US"},
    {"account_key": "t", "kind": "live", "label": "TWR"},
    {"account_key": "m", "kind": "paper", "label": "Main"},
]


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("which account is doing best", questions.ACCOUNTS),
        ("wich account is doing best", questions.ACCOUNTS),
        ("is US better than TWR?", questions.ACCOUNTS),
        ("is paper doing better than live", questions.ACCOUNTS),
        ("what is my winning strategy so far", questions.STRATEGY),
        ("which strategy loses me the most", questions.STRATEGY),
        ("what time of day do I trade best", questions.TIME),
        ("is 15:00 bad for me?", questions.TIME),
        ("which instrument is best", questions.INSTRUMENT),
        ("is MES or FDX better for me", questions.INSTRUMENT),
        ("how long are my positions open", questions.HOLDING),
        ("how long do winners stay open", questions.HOLDING),
        ("find simple winning correlations", questions.PATTERNS),
        ("anything that correlates with winning", questions.PATTERNS),
        ("what costs me most", questions.HABITS),
        ("give me an overview of all accounts", questions.OVERVIEW),
        ("/insights", questions.OVERVIEW),
        ("inisghts", questions.OVERVIEW),
    ],
)
def test_questions_in_plain_words(text, topic):
    assert questions.read_request(text, FOUND, FOUND[0]).topics == (topic,)


def test_the_users_whole_question_gets_everything():
    text = (
        "by looking at all accounts : which account is doing best, what is my winning strategy "
        "so far, or find maybe simple winning correlations, such as time of the day or any "
        "specific trading instrument, or maybe how long positions are open"
    )

    assert questions.read_request(text, FOUND).topics == questions.SECTIONS


@pytest.mark.parametrize(
    "text",
    [
        "hi", "good morning", "what is my balance?", "how is TWR doing", "compare paper and live",
        "what instruments do I have saved?", "what time did my best trade open", "I had my best day",
        "what is the market doing today", "can you explain what a head and shoulders pattern is",
        "Shorting TEST at 20000, stop 20020, target 19950. How many contracts?",
        "closed it. in at 25100 at 09:05, out at 25060 at 09:25, 7 contracts.",
        "my account is 10500 now", "show me my last 5 trades",
    ],
)
def test_other_messages_are_left_alone(text):
    assert questions.read_request(text, FOUND, FOUND[0]) is None


@pytest.mark.parametrize(
    ("text", "key", "kind"),
    [
        ("what is my winning strategy in TWR", "t", None),
        ("best strategy on paper", None, "paper"),
        ("winning strategy in this account", "u", None),
        ("tell us my best strategy", None, None),
        ("is US better than TWR", None, None),
    ],
)
def test_which_accounts_a_question_covers(text, key, kind):
    request = questions.read_request(text, FOUND, FOUND[0])

    assert (request.account_key, request.kind) == (key, kind)


def test_a_question_carries_its_period():
    today = date(2026, 12, 16)

    asked = questions.read_request("best strategy in the last 2 weeks", FOUND)

    assert asked.when(today).start == date(2026, 12, 3)


def test_words_that_are_no_period_are_never_all_trades():
    with pytest.raises(ValueError, match="Or name a topic"):
        questions.from_words(["banana"]).when(date(2026, 12, 16))


@pytest.mark.parametrize("text", ["How I'm doing?", "How I’m doing?", "can you analysr my account?", "brief analysis"])
def test_how_am_i_doing_gets_the_real_report(text):
    assert assistant.is_report_request(text)


# ------------------------------------------------------------- end to end


class NoModel:
    model = "none"

    def problem(self):
        return None

    def chat(self, *args, **kwargs):
        raise AssertionError("The model should not judge which is best.")


class Answers(console.Console):
    def __init__(self, *values):
        self.values, self.shown = list(values), []

    def show(self, text):
        self.shown.append(str(text))

    def ask(self, question):
        if not self.values:
            raise EOFError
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
    first = (today - START.date()).days - 20
    for number, (kind, label, names) in enumerate((
        ("live", "US", ["Pullback"]),
        ("paper", "Main", ["Late breakout chase / FOMO", "Breakout attempt (not a pullback)"]),
    )):
        account = accounts.create_account(
            account_size=10_000, start_balance=10_000, risk_fraction=0.01, leverage=1,
            account_currency="GBP", user_name="Sam", kind=kind, label=label, max_margin_fraction=0.5,
        )
        made[kind] = account
        for day in range(6):
            item = record(
                first + day, 50 - 80 * number * (day % 2), account=account["account_key"],
                hour=10 + number, strategy=names[day % len(names)],
            )
            item["trade_id"] = item["trade_id"][:11]
            (folder / f"{item['trade_id']}-mes.json").write_text(json.dumps(item))
    return made


def ask(world, text, *answers):
    screen = Answers(*answers)
    with console.use(screen):
        talk = assistant.Conversation(NoModel(), ToolRunner(world["paper"]["account_key"]))
        return talk.send(text), "\n".join(screen.shown)


def test_any_chat_can_compare_every_account(world):
    reply, shown = ask(world, "which account is doing best?")

    assert "Python" in reply
    assert "LIVE · US is doing best" in shown and "PAPER · Main" in shown


def test_groups_are_saved_only_once_approved(world):
    before = {path.name: path.read_bytes() for path in world["folder"].glob("*.json")}

    assert "no groups were changed" in ask(world, "group my strategies", "4")[0]
    assert not strategy_groups.load()
    assert "Saved" in ask(world, "group my strategies", "1")[0]
    assert set(strategy_groups.load().values()) == {"Pullback", "Breakthrough"}
    assert {path.name: path.read_bytes() for path in world["folder"].glob("*.json")} == before
    assert "Breakthrough" in ask(world, "what is my winning strategy")[1]


def test_groups_can_be_moved_and_renamed(world):
    ask(world, "group my strategies", "2", "1", "Chasing", "1")

    assert "Chasing" in strategy_groups.load().values()

    ask(world, "group my strategies", "3", "1", "Chases", "1")

    assert "Chases" in strategy_groups.load().values()


def test_groups_can_be_cleared(world):
    ask(world, "group my strategies", "1")

    assert "kept" in ask(world, "clear strategy groups", "")[0]
    assert "cleared" in ask(world, "clear strategy groups", "y")[0]
    assert not strategy_groups.load()


def test_an_unreadable_groups_file_is_said_and_groups_nothing(world):
    path = world["folder"] / "settings" / "strategy-groups.json"
    path.parent.mkdir()
    path.write_text("{broken")

    assert "couldn't be read" in ask(world, "/insights")[1]


def test_groups_are_not_mistaken_for_journals(world):
    ask(world, "group my strategies", "1")

    assert not journal_scan.scan().problems
    assert "settings/" in account_admin.plan_reset(None).untouched


def test_an_archived_account_is_not_compared_and_is_said(world):
    accounts.set_archived([world["live"]["account_key"]], True)

    shown = insight_report.for_request(questions.Request())

    assert "LIVE · US" not in shown and "Not compared: 1 archived account" in shown


def test_command(world, capsys):
    assert cli.main(["insights", "strategy", "last", "3", "months"]) == 0

    out = capsys.readouterr().out
    assert "Winning strategy so far" in out and "###" not in out


def test_command_for_one_account(world, capsys):
    assert cli.main(["insights", "accounts", "--account", "live-us"]) == 0

    assert "PAPER · Main" not in capsys.readouterr().out


def test_command_refuses_what_it_cannot_read(world, capsys):
    assert cli.main(["insights", "banana"]) == 1
    assert "can't read" in capsys.readouterr().err


def test_the_help_prints(capsys):
    with pytest.raises(SystemExit):
        cli.main(["insights", "--help"])

    assert "habits" in capsys.readouterr().out


def test_insights_in_the_app(world):
    saved = chats.create_chat()
    saved.account_id = world["paper"]["account_key"]
    chats.save_chat(saved)
    app = AriaApp(client=NoModel(), loading_seconds=0)

    async def run_app():
        async with app.run_test(size=(140, 40)) as pilot:
            for _ in range(300):
                if not app.starting and len(app.screen_stack) == 1:
                    break
                await pilot.pause(0.02)
            app.query_one(Composer).load_text("/insights")
            await pilot.press("enter")
            session = app.sessions[saved.chat_id]
            for _ in range(300):
                await pilot.pause(0.02)
                if not session.busy and any(e["kind"] == "aria" for e in session.chat.transcript):
                    break
            shown = "\n".join(entry["text"] for entry in session.chat.transcript)
            assert "### Best account" in shown and "LIVE · US is doing best" in shown

    asyncio.run(run_app())
