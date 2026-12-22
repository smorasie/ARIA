"""Trading rules: checking, English, planning, closing, the app. All values are synthetic."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from textual.widgets import OptionList

from aria import account_admin, assistant, chats, cli, console, rule_book, rule_checks
from aria import account_repository as accounts
from aria import instrument_repository as instruments
from aria import journal as journals
from aria import rule_text, rules
from aria.local import database
from aria.position_calculator import futures_entry
from aria.tools import ToolRunner
from aria.tui import panels
from aria.tui.app import AriaApp, Composer
from aria.tui.dialogs import ChoiceDialog
from aria.tui.session import Question

MONDAY = datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc)
LATER = "2099-01-01T00:00:00+00:00"
SYMBOLS = ["FDX", "MES"]
STRATEGIES = ["Pullback", "Breakthrough", "Support and resistance"]


def trade(start=0, net=10.0, minutes=10, **change):
    """A closed journal, opened ``start`` minutes after Monday 09:00."""
    opened = MONDAY + timedelta(minutes=start)
    value = {
        "trade_id": opened.strftime("%y%m%d-%H%M"),
        "metadata": {"date": opened.date().isoformat(), "account_id": "acct-test"},
        "instrument": {"symbol": "MES", "account_currency": "GBP"},
        "plan": {
            "strategy": "Pullback",
            "direction": "long",
            "entry": {"planned_price": 100},
            "stop": {"price": 90},
            "risk": {
                "account_size": 10_000,
                "planned_position_size": 2,
                "planned_risk_account_currency": 80,
                "max_risk_account_currency": 100,
            },
            "reward": {"risk_reward_ratio": 2},
        },
        "execution": {
            "status": "closed",
            "opened_at": opened.strftime("%Y-%m-%dT%H:%MZ"),
            "closed_at": (opened + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%MZ"),
            "actual_entry": 100,
            "quantity": 2,
        },
        "result": {"net_pnl": net},
        "calculation": {
            "contract_multiplier": 4,
            "quote_to_account_rate": 1,
            "initial_margin_per_contract_gbp": 1000,
            "margin_budget_gbp": 5000,
        },
    }
    for path, replacement in change.items():
        *parents, last = path.split("__")
        target = value
        for name in parents:
            target = target.setdefault(name, {})
        target[last] = replacement
    return value


def untimed(**values):
    return trade(**values, execution__opened_at=None, execution__closed_at=None)


def rule(metric, **params):
    return rules.Rule(1, "all", metric, rules.clean_params(metric, params), "warn", True, LATER, LATER)


def outcome(checked, *records):
    _, found = rule_checks.check_history([checked], list(records))
    return sorted((item.trade.trade_id[-4:], item.state) for item in found)


B, U = rule_checks.BROKEN, rule_checks.UNKNOWN


@pytest.mark.parametrize(
    ("metric", "params", "good", "bad"),
    [
        ("risk", {"unit": "account"}, {}, {"execution__quantity": 3}),
        ("risk", {"unit": "account"}, {"execution__actual_entry": 99}, {"execution__actual_entry": 103}),
        ("risk", {"unit": "pct", "limit": 0.8}, {}, {"execution__quantity": 3}),
        ("risk", {"unit": "money", "limit": 80, "currency": "GBP"}, {}, {"execution__quantity": 3}),
        ("loss_trade", {"unit": "account"}, {"result__net_pnl": -100}, {"result__net_pnl": -100.5}),
        ("margin", {"unit": "account"}, {"execution__quantity": 5}, {"execution__quantity": 6}),
        ("margin", {"unit": "pct", "limit": 20}, {}, {"execution__quantity": 3}),
        ("contracts", {"limit": 2}, {}, {"execution__quantity": 3}),
        ("size_plan", {}, {"execution__quantity": 1}, {"execution__quantity": 3}),
        ("stop", {}, {}, {"plan__stop__price": None}),
        ("min_rr", {"limit": 2}, {}, {"plan__reward__risk_reward_ratio": 1.99}),
        ("strategy", {"values": ["pull-back", "PULLBACK"]}, {}, {"plan__strategy": "Scalping"}),
        ("strategy", {"values": ["Pullback"]}, {}, {"plan__strategy": None}),
        ("instrument", {"values": ["mes"]}, {}, {"instrument__symbol": "FDX"}),
        ("hours", {"start": "9:00", "end": "10:00"}, {}, {"start": 61}),
        ("hours", {"start": "22:00", "end": "09:00"}, {}, {"start": 1}),
        ("days", {"days": [0, 1, 2, 3]}, {}, {"start": 4 * 24 * 60}),
        ("hold", {"limit": 10}, {}, {"minutes": 11}),
        (
            "custom", {"text": "Wait for the close"},
            {"review__rule_answers": [{"rule": "wait for the close", "followed": True}]},
            {"review__rule_answers": [{"rule": "Wait for the close", "followed": False}]},
        ),
    ],
)
def test_one_trade_rules(metric, params, good, bad):
    checked = rule(metric, **params)
    assert outcome(checked, trade(**good)) == []
    assert [state for _, state in outcome(checked, trade(**bad))] == [B]


@pytest.mark.parametrize(
    ("metric", "params", "missing"),
    [
        ("risk", {"unit": "account"}, {"plan__risk__planned_risk_account_currency": None}),
        ("risk", {"unit": "pct", "limit": 1}, {"plan__risk__account_size": None}),
        ("risk", {"unit": "money", "limit": 50, "currency": "USD"}, {}),
        ("loss_trade", {"unit": "account"}, {"result__net_pnl": None}),
        ("margin", {"unit": "account"}, {"calculation__margin_budget_gbp": None}),
        ("contracts", {"limit": 2}, {"execution__quantity": [1, 1]}),
        ("size_plan", {}, {"plan__risk__planned_position_size": None}),
        ("min_rr", {"limit": 2}, {"plan__reward__risk_reward_ratio": "two"}),
        ("hours", {"start": "09:00", "end": "10:00"}, {"execution__opened_at": "09:00"}),
        ("hold", {"limit": 10}, {"execution__closed_at": None}),
        ("custom", {"text": "Wait"}, {}),
    ],
)
def test_missing_details_are_never_guessed(metric, params, missing):
    assert [state for _, state in outcome(rule(metric, **params), trade(**missing))] == [U]


def test_trade_counts_flag_only_the_extra_trades():
    day = [trade(minute) for minute in (90, 0, 60, 30)]
    assert outcome(rule("trades_day", limit=3), *day) == [("1030", B)]
    assert outcome(rule("trades_day", limit=3), *day[:3], trade(24 * 60)) == []
    week = [trade(day * 24 * 60) for day in (0, 3, 6, 7)]
    assert outcome(rule("trades_week", limit=2), *week) == [("0900", B)]
    assert len(outcome(rule("trades_day", limit=1), untimed(), untimed(start=30))) == 1


def test_a_filter_only_counts_matching_trades():
    mixed = [trade(0), trade(20, instrument__symbol="FDX"), trade(40), trade(60)]
    assert outcome(rule("trades_day", limit=2, only_symbol="mes"), *mixed) == [("1000", B)]
    only = rule("trades_day", limit=1, only_strategy="Breakthrough")
    assert outcome(only, *mixed) == []


def test_losses_count_only_once_they_had_closed():
    checked = rule("losses_day", limit=2)
    assert outcome(checked, trade(0, -10), trade(20, -10), trade(40)) == [("0940", B)]
    assert outcome(checked, trade(0, -10, minutes=90), trade(20, -10), trade(40)) == []
    unclear = outcome(checked, untimed(net=-10), trade(20, -10), trade(40))
    assert ("0940", U) in unclear and all(state != B for _, state in unclear)


def test_losses_in_a_row_reset_on_a_win_and_each_day():
    checked = rule("losses_row", limit=2)
    assert outcome(checked, trade(0, -5), trade(20, 5), trade(40, -5), trade(60)) == []
    assert outcome(checked, trade(0, 5), trade(20, -5), trade(40, -5), trade(60)) == [("1000", B)]
    assert outcome(checked, trade(0, -5), trade(20, -5), trade(24 * 60)) == []


def test_cooldown():
    checked = rule("cooldown", limit=15)
    assert outcome(checked, trade(0, -5), trade(24)) == [("0924", B)]
    assert outcome(checked, trade(0, -5), trade(25)) == []
    assert outcome(checked, trade(0, 5), trade(11)) == []


def test_daily_loss_flags_the_crossing_and_what_followed():
    checked = rule("loss_day", unit="money", limit=100, currency="GBP")
    day = [trade(0, -60), trade(20, -60), trade(40, 5)]
    assert outcome(checked, *day) == [("0920", B), ("0940", B)]
    assert outcome(checked, trade(0, -100), trade(20, 5)) == [("0920", B)]
    assert outcome(checked, trade(0, -100)) == []
    assert outcome(checked, trade(0, -60), trade(24 * 60, -60)) == []
    assert outcome(checked, untimed(net=-60), untimed(start=20, net=-60)) == [("0920", B)]
    recovered = outcome(checked, untimed(net=-120), untimed(start=20, net=80))
    assert recovered == [("0920", U)]


def test_percent_loss_uses_the_periods_first_balance():
    checked = rule("loss_week", unit="pct", limit=1)
    week = [trade(0, -90), trade(24 * 60, -20, plan__risk__account_size=50_000)]
    assert outcome(checked, *week) == [("0900", B)]


@pytest.mark.parametrize(
    "opened",
    ["2026-03-02T09:00Z", "2026-03-02 09:00", "2026-03-02 09:00 UTC", "2026-03-02T09:00:00Z",
     "2026-03-02T09:00:00", "2026-03-02T10:00:00+01:00"],
)
def test_older_time_layouts_are_read_as_utc(opened):
    record = untimed()
    record["execution"]["entry_time"] = opened
    assert rule_checks.facts(record).opened == MONDAY


def test_odd_journal_values_never_crash_a_check():
    odd = {"trade_id": "x", "execution": {"status": "closed", "quantity": [1]}, "plan": "text",
           "result": {"net_pnl": "lots"}, "metadata": {"date": 5}, "calculation": []}
    examples = {
        "count": {"limit": 2}, "ratio": {"limit": 2}, "none": {}, "values": {"values": ["A"]},
        "hours": {"start": "09:00", "end": "10:00"}, "days": {"days": [1]}, "text": {"text": "A"},
    }
    for metric, kind in rules.METRICS.items():
        params = examples.get(kind.limit, {"unit": "pct", "limit": 1})
        rule_checks.check_history([rule(metric, **params)], [odd, trade()])


def test_trades_from_before_the_rule_are_marked():
    old = rule("stop")
    new = rules.Rule(1, "all", "stop", {}, "warn", True, "", "2026-01-01T00:00:00+00:00")
    record = trade(plan__stop__price=None)
    assert rule_checks.check_history([old], [record])[1][0].before_rule
    assert not rule_checks.check_history([new], [record])[1][0].before_rule


@pytest.mark.parametrize(
    ("text", "metric", "params"),
    [
        ("max 3 trades a day", "trades_day", {"limit": 3}),
        ("don't let me take more than three trades a day", "trades_day", {"limit": 3}),
        ("at most 2 trades a day on FDX", "trades_day", {"limit": 2, "only_symbol": "FDX"}),
        ("max 10 trades a week", "trades_week", {"limit": 10}),
        ("stop after 2 losses in a row", "losses_row", {"limit": 2}),
        ("don't let me trade after 2 losses", "losses_day", {"limit": 2}),
        ("wait 15 minutes after a loss", "cooldown", {"limit": 15}),
        ("max daily loss 2%", "loss_day", {"unit": "pct", "limit": 2}),
        ("max weekly loss £500", "loss_week", {"unit": "money", "limit": 500, "currency": "GBP"}),
        ("warn me if I'm going above my risk limit", "risk", {"unit": "account"}),
        ("don't risk more than 1%", "risk", {"unit": "pct", "limit": 1}),
        ("no loss bigger than my risk limit", "loss_trade", {"unit": "account"}),
        ("stay within my margin cap", "margin", {"unit": "account"}),
        ("max 5 contracts", "contracts", {"limit": 5}),
        ("warn me if I trade more contracts than planned", "size_plan", {}),
        ("never trade without a stop loss", "stop", {}),
        ("minimum 2R", "min_rr", {"limit": 2}),
        ("only trade MES", "instrument", {"values": ["MES"]}),
        ("only trade support and resistance", "strategy", {"values": ["support and resistance"]}),
        ("only trade between 14:30 and 16:30", "hours", {"start": "14:30", "end": "16:30"}),
        ("no trading on Fridays", "days", {"days": [0, 1, 2, 3, 5, 6]}),
        ("never trade on Fridays", "days", {"days": [0, 1, 2, 3, 5, 6]}),
        ("hold no longer than 2 hours", "hold", {"limit": 120}),
    ],
)
def test_english_rules(text, metric, params):
    draft = rule_text.parse(text, SYMBOLS, STRATEGIES)
    assert (draft.metric, draft.params) == (metric, params)


@pytest.mark.parametrize(
    "text",
    [
        "don't trade between 12:00 and 13:00",
        "warn me if I trade between 12:00 and 13:00",
        "never trade from 12:00 to 13:00",
        "trade on Fridays",
        "I should trade without a stop",
        "warn me if I use a stop",
        "don't only trade MES",
        "don't wait 15 minutes after a loss",
        "don't trade FDX",
        "never use scalping strategy",
        "max 3 trades a day and risk 1%",
        "max 3 trades a day unless it is CPI day",
        "only trade between 9:00 and 11:00 UK time",
        "only trade the US market",
        "at least 3 trades a day",
        "max 5% a day",
    ],
)
def test_english_is_never_reversed_or_half_understood(text):
    assert rule_text.parse(text, SYMBOLS, STRATEGIES) is None


@pytest.mark.parametrize(
    ("text", "scope"),
    [("max 3 trades a day for all accounts", "all"), ("for all live accounts: max 3 trades a day", "live"),
     ("max 3 trades a day on every paper account", "paper"), ("max 3 trades a day", None)],
)
def test_english_scope(text, scope):
    assert rule_text.parse(text, SYMBOLS, STRATEGIES).scope == scope


@pytest.mark.parametrize(
    "text",
    ["how am I doing", "what are the rules of scalping", "tell me when I should go long",
     "warn me if price hits 25000", "my account is 10500 now", "/reset",
     "Closed it. In at 100 at 09:10, out at 90 at 09:40. I followed my rules"],
)
def test_other_messages_are_not_taken_as_rules(text):
    assert not rule_book.is_rule_message(text)


@pytest.mark.parametrize(
    ("metric", "params"),
    [("trades_day", {"limit": 0}), ("trades_day", {"limit": 2.5}), ("trades_day", {"limit": True}),
     ("risk", {"limit": 1}), ("risk", {"unit": "pct", "limit": 101}), ("margin", {"unit": "money", "limit": 5}),
     ("strategy", {"values": ["!!"]}), ("hours", {"start": "25:00", "end": "09:00"}),
     ("days", {"days": list(range(7))}), ("custom", {"text": "x\x1b[2J"}), ("nonsense", {})],
)
def test_rules_that_cannot_be_checked_are_refused(metric, params):
    with pytest.raises(ValueError):
        rules.clean_params(metric, params)


class Answers(console.Console):
    def __init__(self, *values):
        self.values, self.asked, self.shown = list(values), [], []

    def show(self, text):
        self.shown.append(str(text))

    def ask(self, question):
        self.asked.append(question)
        if not self.values:
            raise AssertionError(f"Unexpected question: {question}")
        value = self.values.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value

    @property
    def text(self):
        return "\n".join(self.shown)


class NoModel:
    model = "none"

    def problem(self):
        return None

    def chat(self, *args, **kwargs):
        raise AssertionError("The model should not be used for rules.")


class Says(NoModel):
    def __init__(self, reply):
        self.reply = reply

    def chat(self, *args, **kwargs):
        return {"content": self.reply}


@pytest.fixture
def book(tmp_path, monkeypatch):
    folder = tmp_path / "user"
    folder.mkdir()
    monkeypatch.setattr(database, "DB_PATH", folder / "aria.db")
    monkeypatch.setattr(journals, "JOURNAL_DIR", folder)
    database.initialize_database("personal")
    instruments.save_futures_instrument("TEST", "Test Future", "GBP", 1, 1, 500, "GBP")

    def account(kind, label):
        return accounts.create_account(
            account_size=10_000, start_balance=10_000, risk_fraction=0.01, leverage=1,
            account_currency="GBP", kind=kind, label=label, max_margin_fraction=0.5,
        )

    return {"live": account("live", "US"), "paper": account("paper", "Main")}


def planned(account, *, at=None, strategy=None):
    data, _ = futures_entry(
        account, 20_000, 20_020, 19_950, 1, 1, "GBP", 1, initial_margin_account=500,
        instrument="TEST",
    )
    path = journals.create_journal(data, account=account, now=at, strategy=strategy)
    return journals.read_journal(path)


def chat(account, text, *answers, model=None):
    screen = Answers(*answers)
    with console.use(screen):
        talk = assistant.Conversation(model or NoModel(), ToolRunner(account["account_key"]))
        return talk.send(text), screen


def plan(account, *answers, strategy=None, what_if=False, said=""):
    runner, screen = ToolRunner(account["account_key"]), Answers(*answers)
    runner.record_user_message(f"short TEST 20000 stop 20020 target 19950 {said}")
    arguments = dict(symbol="TEST", entry=20_000, stop=20_020, target=19_950, strategy=strategy)
    with console.use(screen):
        return json.loads(runner.run("plan_trade", arguments | {"what_if": what_if})), screen


def test_adding_from_chat_shows_past_trades_and_confirms(book):
    reply, screen = chat(book["paper"], "add a rule: max 3 trades a day", "", "", "")
    assert reply == "Rule #1 saved: At most 3 trades a day."
    saved = rules.get_rule(1)
    assert (saved.scope, saved.action) == (book["paper"]["account_key"], "warn")
    assert "would flag 0 of 0 past trades" in screen.text
    assert screen.asked[-1].endswith("[Y/n]: ")


def test_a_live_rule_needs_a_yes_and_asks_before_plans_by_default(book):
    reply, screen = chat(book["live"], "add a rule: max 3 trades a day", "", "", "")
    assert reply == "OK, no rule was saved." and screen.asked[-1].endswith("[y/N]: ")
    chat(book["live"], "add a rule: max 3 trades a day", "", "", "y")
    assert rules.list_rules()[0].action == "ask"


def test_scope_in_words_is_not_another_accounts_name(book):
    chat(book["paper"], "add a rule: max 3 trades a day for all live accounts", "", "y")
    assert rules.list_rules()[0].scope == "live"


def test_this_chats_own_account_can_be_named(book):
    chat(book["live"], "add a rule: max 3 trades a day for live US", "", "y")
    assert rules.list_rules()[0].scope == book["live"]["account_key"]


def test_another_accounts_rule_is_refused(book):
    reply, _ = chat(book["paper"], "add a rule: max 3 trades a day for live US")
    assert "haven't done anything" in reply and not rules.list_rules()


def test_a_rule_statement_does_not_change_the_accounts_risk(book):
    chat(book["paper"], "add a rule: risk 3% per trade", "", "", "y")
    assert accounts.retrieve_active_account(book["paper"]["account_key"])["risk_fraction"] == 0.01
    assert rules.list_rules()[0].params == {"unit": "pct", "limit": 3}


def test_menu_and_own_words(book):
    number = str(list(rules.METRICS).index("trades_day") + 1)
    chat(book["paper"], "add a rule", number, "4", "", "", "", "", "y")
    chat(book["paper"], "add a rule: wait for the candle to close", "1", "", "", "y")
    assert [saved.metric for saved in rules.list_rules()] == ["trades_day", "custom"]


def test_missing_limit_is_asked_for(book):
    chat(book["paper"], "add a rule: daily loss limit 500", "2", "500", "", "", "y")
    assert rules.list_rules()[0].params == {"unit": "money", "limit": 500, "currency": "GBP"}


def test_money_in_another_currency_is_refused(book):
    reply, _ = chat(book["paper"], "add a rule: max daily loss $200")
    assert "GBP" in reply and not rules.list_rules()


def test_cancelling_saves_nothing(book):
    with pytest.raises(EOFError):
        chat(book["paper"], "add a rule: always use a stop", EOFError())
    assert not rules.list_rules()


def test_change_pause_resume_delete(book):
    key = book["paper"]["account_key"]
    rules.save_rule("trades_day", {"limit": 3}, key, "warn")
    chat(book["paper"], "change rule 1 to max 4 trades a day", "y")
    assert rules.get_rule(1).params == {"limit": 4}
    chat(book["paper"], "change rule 1", "3", "2", "y")
    assert rules.get_rule(1).action == "ask"
    chat(book["paper"], "pause rule 1", "y")
    assert not rules.get_rule(1).enabled
    chat(book["paper"], "resume rule #1")
    assert rules.get_rule(1).enabled
    chat(book["paper"], "delete rule 1", "")
    assert rules.list_rules()
    chat(book["paper"], "delete rule 1", "y")
    assert not rules.list_rules()


def test_a_chat_cannot_change_another_accounts_rule(book):
    rules.save_rule("stop", {}, book["live"]["account_key"], "warn")
    assert "no rule #1" in chat(book["paper"], "delete rule 1")[0]


def test_numbers_are_never_reused_and_repeats_are_refused(book):
    rules.save_rule("stop", {}, "all", "warn")
    with pytest.raises(ValueError, match="already"):
        rules.save_rule("stop", {}, "all", "ask")
    rules.delete_rule(1)
    assert rules.save_rule("stop", {}, "all", "warn").rule_id == 2


def test_changing_only_the_action_keeps_the_rules_date(book):
    first = rules.save_rule("trades_day", {"limit": 3}, "all", "warn")
    with database.get_conn() as conn:
        conn.execute("UPDATE trading_rules SET set_at = '2026-01-01T00:00:00+00:00'")
    first = rules.get_rule(first.rule_id)
    assert rules.save_rule("trades_day", {"limit": 3}, "all", "ask", replacing=first).set_at == first.set_at
    assert rules.save_rule("trades_day", {"limit": 4}, "all", "ask", replacing=first).set_at != first.set_at


@pytest.mark.parametrize(("action", "made"), [("warn", True), ("ask", False)])
def test_a_plan_that_breaks_a_rule(book, action, made):
    rules.save_rule("trades_day", {"limit": 1}, "all", action)
    now = datetime.now(timezone.utc)
    # Today, but in another minute, as a repeat in the same minute is refused.
    planned(book["paper"], at=now.replace(hour=0 if now.hour else 23, minute=0))
    result, screen = plan(book["paper"], "")
    assert "This would be trade 2 of the day" in screen.text
    assert bool(result["journal"]) is made
    if action == "ask":
        assert screen.asked[-1].endswith("anyway? [y/N]: ")


def test_an_ask_can_be_overruled(book):
    rules.save_rule("min_rr", {"limit": 5}, "all", "ask")
    assert plan(book["live"], "y")[0]["journal"]


def test_a_plan_within_the_rules_is_not_questioned_more(book):
    rules.save_rule("risk", {"unit": "account"}, "all", "ask")
    result, screen = plan(book["paper"], "")
    assert result["journal"] and len(screen.asked) == 1 and "Rule warning" not in screen.text


def test_plan_warns_that_the_days_loss_could_pass_the_limit(book):
    rules.save_rule("loss_day", {"unit": "money", "limit": 50, "currency": "GBP"}, "all", "warn")
    assert "could reach" in plan(book["paper"], "n")[1].text


def test_the_model_cannot_supply_the_strategy_for_a_rule(book):
    rules.save_rule("strategy", {"values": ["Pullback"]}, "all", "warn")
    result, screen = plan(book["paper"], "Scalping", "y", strategy="Pullback")
    assert "Which strategy" in screen.asked[0] and "Scalping" in screen.text
    assert journals.load_journal(result["trade_id"])["plan"]["strategy"] == "Scalping"


def test_a_strategy_the_user_named_is_used(book):
    rules.save_rule("strategy", {"values": ["Pullback"]}, "all", "ask")
    result, screen = plan(book["paper"], "y", said="pullback")
    assert len(screen.asked) == 1
    assert journals.load_journal(result["trade_id"])["plan"]["strategy"] == "Pullback"


def test_a_what_if_warns_and_asks_nothing(book):
    rules.save_rule("min_rr", {"limit": 5}, "all", "ask")
    rules.save_rule("custom", {"text": "Wait"}, "all", "ask")
    result, screen = plan(book["paper"], what_if=True)
    assert "Rule warning" in screen.text and not screen.asked and not result["journal"]


def test_own_rule_is_asked_at_plan_and_close(book):
    rules.save_rule("custom", {"text": "Wait for the close"}, "all", "warn")
    result, _ = plan(book["paper"], "y", "y")
    saved = journals.load_journal(result["trade_id"])
    assert saved["plan"]["rule_answers"] == [{"rule": "Wait for the close", "followed": True}]
    screen = Answers("n")
    with console.use(screen):
        answers = rule_book.ask_at_close(book["paper"], saved)
        closed = journals.close_journal(
            saved["trade_id"], actual_entry=20_000, exit_price=19_990, quantity=1,
            opened_at=datetime.now(timezone.utc), closed_at=datetime.now(timezone.utc),
            realised_pnl=10, rule_answers=answers,
        )
        rule_book.show_after_close(book["paper"], closed)
    assert "You said you didn't follow it" in screen.text


def test_closing_shows_what_broke_and_still_saves(book, monkeypatch):
    monkeypatch.setattr(journals, "now", lambda: MONDAY.replace(hour=12))
    rules.save_rule("size_plan", {}, "all", "warn")
    saved = planned(book["paper"], at=MONDAY)
    runner, screen = ToolRunner(book["paper"]["account_key"]), Answers("", "", "", "", "y", "n")
    runner.record_user_message("closed 20000 at 09:05 out 19990 at 09:20, 9 contracts")
    with console.use(screen):
        result = json.loads(runner.run("close_trade", {
            "opening_price": 20_000, "closing_price": 19_990, "contracts": 9,
            "opening_time": "09:05", "closing_time": "09:20", "notes": ["closed"],
        }))
    assert result["trade_id"] == saved["trade_id"]
    assert "This trade broke your rules" in screen.text and "Traded 9" in screen.text
    assert journals.load_journal(saved["trade_id"])["execution"]["status"] == "closed"


def test_a_failed_check_never_hides_a_saved_close(book, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk")

    monkeypatch.setattr(rules, "list_rules", broken)
    screen = Answers()
    with console.use(screen):
        rule_book.show_after_close(book["paper"], {"trade_id": "x"})
    assert "The trade is saved" in screen.text


def closed_with_break(account):
    saved = planned(account, at=MONDAY)
    journals.close_journal(
        saved["trade_id"], actual_entry=20_000, exit_price=19_990, quantity=9,
        opened_at=MONDAY, closed_at=MONDAY + timedelta(minutes=5), realised_pnl=90,
    )
    return saved


def test_past_breaks_show_in_the_report_list_and_panel(book):
    account = book["paper"]
    saved = closed_with_break(account)
    rules.save_rule("size_plan", {}, "all", "warn")
    report = rule_book.report(account)
    assert "1 of 1 closed trades broke a rule" in report and "before you set that rule" in report
    assert "+90.00 GBP" in report
    screen = Answers()
    with console.use(screen):
        ToolRunner(account["account_key"]).run("list_trades", {})
    assert saved["trade_id"] in screen.text and "✗ rule #1" in screen.text
    assert "1 of 1 trades" in panels.side_panels(account["account_key"])[4].plain
    other = rule_book.report(book["live"])
    assert "0 of 0 closed trades" in other


def test_paused_rules_are_not_checked(book):
    closed_with_break(book["paper"])
    saved = rules.save_rule("size_plan", {}, "all", "warn")
    rules.set_enabled(saved.rule_id, False)
    assert "Every rule is paused" in rule_book.report(book["paper"])


def test_the_report_question_never_reaches_the_model(book):
    rules.save_rule("stop", {}, "all", "warn")
    reply, screen = chat(book["paper"], "did I break any rules today?")
    assert "Python" in reply and "Today: 0 of 0" in screen.text


@pytest.mark.parametrize(
    "text",
    ["keep me to 3 trades a day", "can you keep me to 3 trades a day?",
     "I want to limit myself to 3 trades per day", "limit me to three trades a day",
     "I have a new rule, max 3 trades a day", "can you warn me if I take more than 3 trades a day?"],
)
def test_a_limit_in_plain_words_becomes_a_rule(book, text):
    chat(book["paper"], text, "", "", "y")
    assert [(saved.metric, saved.params) for saved in rules.list_rules()] == [("trades_day", {"limit": 3})]


def test_keeping_to_the_accounts_own_limit(book):
    chat(book["paper"], "keep me to my risk limit", "", "", "y")
    assert rules.list_rules()[0].params == {"unit": "account"}


@pytest.mark.parametrize(
    "text",
    ["can you set rules for my trading?", "can you add a rule?", "could you make rules for me?",
     "can you track if I overtrade?", "can you add a rule about being patient?"],
)
def test_a_question_about_rules_gets_help_not_a_rule(book, text):
    reply, screen = chat(book["paper"], text)
    assert reply == rule_book.HELP and not screen.asked and not rules.list_rules()


def test_an_invented_tool_is_not_shown_as_json(book):
    made_up = '{"name": "add a rule", "arguments": {"rule": "max 4"}}'
    reply, _ = chat(book["paper"], "do the thing", model=Says(made_up))
    assert reply == assistant.UNKNOWN_ACTION


@pytest.mark.parametrize(
    "claim", ["I'll keep track of your trades.", "I will monitor that for you.", "I'll keep you to three.",
              "I'll keep that in mind for your trading."]
)
def test_a_promise_to_watch_is_flagged(book, claim):
    reply, _ = chat(book["paper"], "keep an eye on me", model=Says(claim))
    assert assistant.NO_RULE_NOTE in reply


def test_a_models_claim_about_rules_is_flagged(book):
    reply, _ = chat(book["paper"], "keep an eye on me", model=Says("Sure, I'll warn you after 3 trades."))
    assert assistant.NO_RULE_NOTE in reply


def test_reset_erases_only_that_accounts_rules(book):
    key = book["live"]["account_key"]
    for scope in (key, "live", "all", book["paper"]["account_key"]):
        rules.save_rule("stop", {}, scope, "warn")
    plan_made = account_admin.plan_reset([key])
    assert "Rules erased: 1" in account_admin.preview(plan_made, True, False, False)
    account_admin.reset(
        plan_made, typed=plan_made.phrase, keep_journals=True, delete_chats=False, delete_backups=False
    )
    assert len(rules.list_rules()) == 3
    accounts.erase_accounts(None)
    assert not rules.list_rules()


def test_a_rule_added_after_the_preview_stops_a_reset(book):
    made = account_admin.plan_reset([book["live"]["account_key"]])
    rules.save_rule("stop", {}, book["live"]["account_key"], "warn")
    with pytest.raises(RuntimeError, match="changed"):
        account_admin.reset(
            made, typed=made.phrase, keep_journals=True, delete_chats=False, delete_backups=False
        )


def test_an_archived_account_takes_no_new_rule(book):
    accounts.set_archived([book["live"]["account_key"]], True)
    with pytest.raises(accounts.AccountArchivedError):
        rules.save_rule("stop", {}, book["live"]["account_key"], "warn")


def test_commands(book, monkeypatch, capsys):
    replies = iter(["", "", "y", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    assert cli.main(["rules", "add", "max", "3", "trades", "a", "day", "--account", "live-us"]) == 0
    assert rules.list_rules()[0].scope == book["live"]["account_key"]
    assert cli.main(["rules"]) == 0
    assert "#1 At most 3 trades a day" in capsys.readouterr().out
    assert cli.main(["rules", "delete", "1"]) == 0
    assert not rules.list_rules()


def test_a_command_for_every_account_does_not_ask_which(book, monkeypatch):
    replies = iter(["", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    assert cli.main(["rules", "add", "max", "3", "trades", "a", "day", "for", "all", "accounts"]) == 0
    assert rules.list_rules()[0].scope == "all"


def test_account_option_before_the_subcommand_is_kept():
    for words in (["rules", "--account", "a", "delete", "1"], ["rules", "delete", "1", "--account", "a"]):
        assert cli.build_parser().parse_args(words).account == "a"


def test_upgrade_keeps_a_backup(book):
    with database.get_conn() as conn:
        conn.execute("DROP TABLE trading_rules")
        conn.execute("UPDATE schema_version SET version = 7")
    database.initialize_database("personal")
    assert list((database.DB_PATH.parent / "backups").glob("*-before-v8/aria.db"))
    assert rules.list_rules() == []


@pytest.mark.parametrize(
    ("label", "default"),
    [("Number [2]: ", "2"), ("Margin cap [50]: ", "50"), ("Save? [y/N]: ", None),
     ("Followed? [y/n, Enter to skip]: ", None), ("Number: ", None)],
)
def test_the_app_shows_what_enter_chooses(label, default):
    assert Question(label).default == default


def test_f4_opens_rules_in_the_chat(book):
    rules.save_rule("stop", {}, "all", "warn")

    async def scenario():
        saved = chats.create_chat()
        saved.account_id = book["paper"]["account_key"]
        chats.save_chat(saved)
        app = AriaApp(client=NoModel(), loading_seconds=0)
        async with app.run_test(size=(140, 40)) as pilot:
            for _ in range(200):
                if not app.starting:
                    break
                await pilot.pause(0.02)
            await pilot.press("f4")
            for _ in range(200):
                if isinstance(app.screen, ChoiceDialog) and isinstance(app.focused, OptionList):
                    break
                await pilot.pause(0.02)
            assert isinstance(app.screen, ChoiceDialog)
            await pilot.press("enter")
            session = app.sessions[saved.chat_id]
            for _ in range(200):
                if not session.busy and any(
                    entry["kind"] == "aria" for entry in session.chat.transcript
                ):
                    break
                await pilot.pause(0.02)
            shown = "\n".join(entry["text"] for entry in session.chat.transcript)
            assert "#1 Every trade has a stop" in shown
            assert isinstance(app.focused, Composer)

    asyncio.run(scenario())


# Found when the user first tried rules


def lost(account, count):
    for number in range(count):
        at = MONDAY + timedelta(minutes=20 * number)
        saved = planned(account, at=at)
        journals.close_journal(
            saved["trade_id"], actual_entry=20_000, exit_price=20_020, quantity=1,
            opened_at=at, closed_at=at + timedelta(minutes=5), realised_pnl=-20,
        )


@pytest.mark.parametrize(
    "text",
    ["at most 3 loses per day", "Loses per day: max 3 per day", "Loses per dat: max 3 per day",
     "Losing trades per day: 3", "losses per day max 3", "3 losses a day max",
     "max 3 losses/day", "no more than 3 loosing trades per day",
     "at most 3 losses per day on all instruments"],
)
def test_losses_per_day_as_people_type_it(text):
    draft = rule_text.parse(text, SYMBOLS, STRATEGIES)
    assert (draft.metric, draft.params) == ("losses_day", {"limit": 3})


@pytest.mark.parametrize(
    ("text", "metric"),
    [("Trades per day: max 3 trades a day", "trades_day"), ("trades per week: 10", "trades_week"),
     ("losses per day: max 2%", "loss_day"), ("risk per trade: max 1%", "risk")],
)
def test_the_menus_own_layout_is_understood(text, metric):
    assert rule_text.parse(text, SYMBOLS, STRATEGIES).metric == metric


def test_a_slip_in_spelling_still_adds_the_rule(book):
    chat(book["paper"], "add new rule - at most 3 loses per day", "", "", "y")
    assert [(r.metric, r.params) for r in rules.list_rules()] == [("losses_day", {"limit": 3})]


def test_all_is_not_the_name_of_an_instrument(book):
    number = str(list(rules.METRICS).index("trades_day") + 1)
    chat(book["paper"], "add a rule", number, "4", "all", "any", "", "", "y")
    assert rules.list_rules()[0].params == {"limit": 4}


def test_an_unknown_instrument_is_asked_again(book):
    number = str(list(rules.METRICS).index("trades_day") + 1)
    _, screen = chat(book["paper"], "add a rule", number, "4", "TSET", "test", "", "", "", "y")
    assert "I don't know" in screen.text and "TEST" in screen.text
    assert rules.list_rules()[0].params == {"limit": 4, "only_symbol": "TEST"}


def test_an_all_saved_as_an_instrument_covers_every_instrument(book):
    with database.get_conn() as conn:
        conn.execute(
            """INSERT INTO trading_rules (scope, metric, params, action, created_at, set_at)
               VALUES ('all', 'custom', ?, 'warn', ?, ?)""",
            (json.dumps({"only_symbol": "ALL", "text": "Loses per dat: max 3 per day"}), LATER, LATER),
        )
    lost(book["paper"], 1)
    report = rule_book.report(book["paper"])
    assert "on ALL" not in report and "no breaks found" not in report
    assert "can't check 1" in report and "1 couldn't be fully checked" in report
    assert "change rule 1 to stop after 3 losses a day" in report


def test_a_rule_typed_at_the_menu(book):
    chat(book["paper"], "add a rule", "max 4 trades a day", "", "", "y")
    assert rules.list_rules()[0].params == {"limit": 4}


def test_own_words_that_can_be_counted_are_offered_as_a_check(book):
    number = str(len(rules.METRICS))
    _, screen = chat(
        book["paper"], "add a rule", number, "Loses per dat: max 3 per day", "", "", "", "", "", "y"
    )
    assert "I can check that myself" in screen.text
    assert rules.list_rules()[0].metric == "losses_day"


def test_a_rule_typed_at_the_change_menu(book):
    lost(book["paper"], 4)
    rules.save_rule("custom", {"text": "Loses per dat: max 3 per day"}, "all", "warn")
    chat(book["paper"], "change rule 1", "Loses per day: max 3 per day", "y")
    changed = rules.get_rule(1)
    assert (changed.metric, changed.scope) == ("losses_day", "all")
    assert "broken 1" in rule_book.report(book["paper"])


def test_a_filter_matching_nothing_is_said(book):
    lost(book["paper"], 1)
    rules.save_rule("stop", {"only_symbol": "MES"}, "all", "warn")
    assert "no trades it applies to" in rule_book.report(book["paper"])
