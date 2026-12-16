"""Several accounts: assigning journals, scoping, and keeping them apart. All synthetic."""

import asyncio
import json
import shutil
import sqlite3
from datetime import datetime, timezone

import pytest
from textual.widgets import Input, OptionList, Static

from aria import account_repository as accounts
from aria import account_scope, account_setup, analysis, assistant, chats, cli, journal_scan, prompts
from aria import exchange_rates as rates
from aria import instrument_repository as instruments
from aria import journal as journals
from aria.local import database
from aria.position_calculator import futures_entry
from aria.tools import TOOL_SCHEMAS, ToolRunner
from aria.tui.app import AriaApp, Composer
from aria.tui.dialogs import AccountDialog, ChoiceDialog, SetupDialog, UserNameDialog
from aria.tui.loading import LoadingScreen

NOW = datetime(2026, 2, 10, 9, 0, tzinfo=timezone.utc)
PLAN = {"symbol": "TEST", "entry": 20000, "stop": 20020, "target": 19950}
PLAN_TEXT = "Short TEST at 20000, stop 20020, target 19950"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "user"
    path.mkdir()
    monkeypatch.setattr(database, "DB_PATH", path / "aria.db")
    monkeypatch.setattr(journals, "JOURNAL_DIR", path)
    database.initialize_database("personal")
    return path


def _account(kind, label, size=20_000, margin=0.5, currency="GBP"):
    return accounts.create_account(
        account_size=size, risk_fraction=0.01, leverage=1, account_currency=currency,
        user_name="Sam", kind=kind, label=label, max_margin_fraction=margin,
    )


@pytest.fixture
def three(folder):
    instruments.save_futures_instrument(
        symbol="TEST", name="Test Future", quote_currency="EUR", contract_multiplier=1,
        tick_size=1, initial_margin=1200, initial_margin_currency="GBP",
    )
    rates.save_rate("EUR", "GBP", 0.8)
    return {
        "us": _account("live", "US", margin=0.3),
        "twr": _account("live", "TWR", size=5000),
        "paper": _account("paper", "Main", size=10_000),
    }


@pytest.fixture
def answers(monkeypatch):
    asked = []

    def install(*values):
        pending = list(values)

        def fake_input(prompt=""):
            asked.append(prompt)
            if not pending:
                raise AssertionError(f"Unexpected question: {prompt}")
            return pending.pop(0)

        monkeypatch.setattr("builtins.input", fake_input)
        return asked

    install()
    return install


class NoModel:
    model = "none"

    def problem(self):
        return None

    def chat(self, *args, **kwargs):
        raise AssertionError("The model should not be used here.")


def _calculated(symbol="TEST"):
    data, _ = futures_entry(
        {"account_size": 10_000, "risk_fraction": 0.01, "account_currency": "GBP"},
        entry=20_000, stop=20_020, target=19_950, contract_multiplier=1, tick_size=1,
        quote_currency="EUR", quote_to_account_rate=0.8, initial_margin_quote=500,
        instrument=symbol,
    )
    return data


def _journal(account=None, *, minute=0, net=None, label="keep", symbol="TEST", owner_id="keep"):
    path = journals.create_journal(
        _calculated(symbol), now=NOW.replace(minute=minute), account=account
    )
    journal = json.loads(path.read_text())
    if account is None:
        # As written before accounts existed.
        del journal["metadata"]["account_id"]
    if label != "keep":
        journal["metadata"]["account_type"] = label
    if owner_id != "keep":
        journal["metadata"]["account_id"] = owner_id
    if net is not None:
        journal["execution"]["status"] = "closed"
        journal["result"]["net_pnl"] = net
    path.write_text(json.dumps(journal, indent=2))
    return path


def _owner(path):
    return journals.account_id_of(json.loads(path.read_text()))


# ------------------------------------------------------------------- accounts


def test_accounts_keep_their_own_balance_risk_and_margin(three):
    accounts.update_account(account_size=4638, account_key=three["twr"]["account_key"])

    sizes = {a["label"]: a["account_size"] for a in accounts.list_accounts()}

    assert sizes == {"US": 20_000, "TWR": 4638, "Main": 10_000}
    with pytest.raises(accounts.AccountChoiceError):
        accounts.update_account(account_size=1)
    with pytest.raises(accounts.AccountNotFoundError):
        accounts.update_account(account_size=1, account_key="acct-gone")


def test_names_are_unique_within_paper_and_within_live(three):
    with pytest.raises(accounts.AccountAlreadyExistsError):
        _account("live", "us")
    with pytest.raises(accounts.AccountAlreadyExistsError):
        accounts.update_account(label="twr", account_key=three["us"]["account_key"])
    assert _account("paper", "US")["kind"] == "paper"


@pytest.mark.parametrize("label", ["", " ", "x" * 17, "../x", "{bad}", "-us"])
def test_bad_account_names_are_refused(folder, label):
    with pytest.raises(ValueError):
        _account("live", label)


def test_a_deleted_accounts_key_is_never_given_to_the_next_one(folder):
    old = _account("paper", "Main")
    accounts.delete_account(old["id"])

    assert _account("paper", "Main")["account_key"] != old["account_key"]


@pytest.mark.parametrize(("name", "label"), [("live-us", "US"), ("LIVE · TWR", "TWR"), ("main", "Main")])
def test_accounts_are_found_by_name(three, name, label):
    assert accounts.find_account(name)["label"] == label


# ------------------------------------------------------------------ migration


def test_upgrade_backs_up_everything_and_does_not_guess_the_old_profiles_kind(
    tmp_path, monkeypatch
):
    old_migrations = tmp_path / "v4"
    old_migrations.mkdir()
    real = database.MIGRATIONS_PATH
    for path in real.glob("000[234]_*.sql"):
        shutil.copy(path, old_migrations)
    folder = tmp_path / "user"
    (folder / "chats").mkdir(parents=True)
    monkeypatch.setattr(database, "DB_PATH", folder / "aria.db")
    monkeypatch.setattr(database, "MIGRATIONS_PATH", old_migrations)
    database.initialize_database("personal")
    with database.get_conn() as conn:
        conn.execute(
            "INSERT INTO account_profiles (user_name, account_size, risk_fraction, leverage, "
            "account_currency, created_at, updated_at, last_confirmed_at) "
            "VALUES ('Sam', 5000, 0.01, 1, 'GBP', 'c', 'u', 'l')"
        )
    (folder / "260210-0900-test.json").write_text("journal")
    (folder / "chats" / "one.json").write_text("chat")
    monkeypatch.setattr(database, "MIGRATIONS_PATH", real)

    database.initialize_database("personal")
    database.initialize_database("personal")  # nothing left to back up

    backup, = (folder / "backups").iterdir()
    assert (backup / "260210-0900-test.json").read_text() == "journal"
    assert (backup / "chats" / "one.json").read_text() == "chat"
    with sqlite3.connect(backup / "aria.db") as copy:
        assert copy.execute("SELECT version FROM schema_version").fetchone()[0] == 4
        assert copy.execute("SELECT account_size FROM account_profiles").fetchone()[0] == 5000
    assert accounts.list_accounts() == []
    assert accounts.unfinished_profile()["account_size"] == 5000

    first = _account("live", "US", size=21_000)

    assert accounts.unfinished_profile() is None
    assert accounts.list_accounts() == [first]
    assert first["user_name"] == "Sam"


def test_a_new_database_needs_no_backup(folder):
    assert not (folder / "backups").exists()


# -------------------------------------------------------------------- scanner


@pytest.mark.parametrize(
    ("label", "kind", "name"),
    [
        ("live-us", "live", "US"),
        ("live-twr", "live", "TWR"),
        ("live", "live", "Main"),
        ("paper", "paper", "Main"),
        ("Paper trading / demo", "paper", "Main"),
        ("Paper trading (screenshot)", "paper", "Main"),
        ("paper-swing", "paper", "Swing"),
        ("Paper trading / replay context not explicitly confirmed", None, None),
        ("paper or live?", None, None),
        ("not live", None, None),
        (None, None, None),
    ],
)
def test_labels_only_suggest_an_account_when_they_are_clear(label, kind, name):
    assert journal_scan.classify(label)[1:] == (kind, name)


def test_scan_groups_spellings_and_orders_the_questions(folder):
    labels = ["paper", None, "Paper trading / demo", "live-us", "paper, not confirmed", None]
    for minute, label in enumerate(labels):
        _journal(minute=minute, label=label)

    found = journal_scan.scan()

    assert [(g.kind, len(g.items)) for g in found.groups] == [
        ("live", 1), ("paper", 2), (None, 2), (None, 1),
    ]
    assert (found.read, found.unassigned, found.problems) == (6, 6, [])


def test_assigned_journals_are_not_asked_about_again(three):
    _journal(three["paper"])

    assert journal_scan.scan().groups == []


def test_an_account_that_no_longer_exists_is_asked_about_again(three):
    _journal(three["paper"], owner_id="acct-gone")

    group, = journal_scan.scan().groups

    assert "no longer has" in group.title


def test_assigning_adds_one_line_and_keeps_the_original(three, folder):
    path = folder / "260210-0900-test.json"
    original = (
        '{\n   "trade_id": "260210-0900",\n   "metadata": {\n      "account_type": null\n   },\n'
        '   "instrument": {"symbol": "TEST"}, "plan": {"size": 50.00, "note": "\\u2014"},\n'
        '   "execution": {"status": "planned"}\n}\n'
    )
    path.write_text(original)
    group, = journal_scan.scan().groups
    key = three["paper"]["account_key"]

    assert journal_scan.assign(group.items, key) == (1, [])

    assert path.read_text() == original.replace(
        '"account_type"', f'"account_id": "{key}",\n      "account_type"'
    )
    backup, = (folder / "backups").glob("*-assign/*.json")
    assert backup.read_text() == original


def test_assigning_works_for_empty_metadata_and_a_stale_id(three, folder):
    empty = folder / "260210-0800-test.json"
    empty.write_text(json.dumps({
        "trade_id": "260210-0800", "metadata": {}, "instrument": {"symbol": "T"},
        "plan": {}, "execution": {},
    }))
    stale = _journal(three["paper"], owner_id="acct-gone")
    key = three["twr"]["account_key"]

    for group in journal_scan.scan().groups:
        assert journal_scan.assign(group.items, key) == (len(group.items), [])

    assert _owner(empty) == _owner(stale) == key


def test_a_file_changed_after_the_scan_is_left_alone(three):
    path = _journal()
    group, = journal_scan.scan().groups
    path.write_text(path.read_text() + "\n")

    saved, problems = journal_scan.assign(group.items, three["paper"]["account_key"])

    assert saved == 0 and "changed" in problems[0]
    assert _owner(path) is None


def test_assigning_to_a_missing_account_is_refused(three):
    path = _journal()
    group, = journal_scan.scan().groups

    with pytest.raises(LookupError):
        journal_scan.assign(group.items, "acct-gone")
    assert _owner(path) is None


@pytest.mark.parametrize(
    ("name", "content", "problem"),
    [
        ("260210-1700-test.json", '{"trade_id": "260210-17', "Unterminated"),
        ("260210-1701-test.json", "[]", "not a journal"),
        ("260210-1702-test.json", '{"trade_id": "260210-1702"}', "metadata section"),
        (
            "260210-1703-test.json",
            '{"trade_id": "260210-1703", "metadata": {"account_type": 7}, '
            '"instrument": {}, "plan": {}, "execution": {}}',
            "must be text",
        ),
        ("my-trade.json", "{}", "name must look like"),
    ],
)
def test_bad_files_are_listed_and_break_nothing(three, folder, name, content, problem):
    _journal(three["paper"])
    (folder / name).write_text(content)

    found = journal_scan.scan()

    assert problem in found.problems[0]
    assert found.read == 1
    assert len(journals.planned_journals()) == 1
    analysis.build_report(analysis.load_journal_data())


def test_a_dangling_link_breaks_nothing(three, folder):
    (folder / "260210-1704-test.json").symlink_to(folder / "missing")

    assert len(journal_scan.scan().problems) == 1
    assert len(analysis.load_journal_data().problems) == 1
    assert journals.planned_journals() == []


def test_starting_values_never_include_a_balance(folder):
    _journal(label="live-us")

    values = journal_scan.scan().groups[0].starting_values()

    assert values == {
        "kind": "live", "label": "US", "currency": "GBP", "risk": "1", "margin": "50",
    }


# ------------------------------------------------------------------ trade IDs


def test_same_minute_plans_in_different_accounts_get_different_ids(three):
    first = _journal(three["us"])
    second = _journal(three["twr"])
    third = _journal(three["paper"], symbol="OTHER")

    ids = ["260210-0900", "260210-0900.2", "260210-0900.3"]
    assert [journals.read_journal(p)["trade_id"] for p in (first, second, third)] == ids
    for path, trade_id in zip((first, second, third), ids):
        assert journals.journal_path(trade_id) == path
    assert len(journals.journal_paths()) == 3


def test_the_same_plan_twice_is_still_refused(three):
    _journal(three["us"])

    with pytest.raises(journals.JournalExistsError):
        _journal(three["us"])


@pytest.mark.parametrize("text", ["I skipped 260210-0900.2", "I skipped 260210-0900.2."])
def test_a_numbered_id_works_in_chat(three, answers, text):
    _journal(three["paper"])
    second = _journal(three["paper"], symbol="OTHER")
    answers("y")

    assistant.Conversation(NoModel(), ToolRunner(three["paper"]["account_key"])).send(text)

    assert json.loads(second.read_text())["execution"]["status"] == "not_taken"


def test_a_numbered_id_can_be_deleted_in_chat(three, answers):
    first = _journal(three["paper"])
    second = _journal(three["paper"], symbol="OTHER")
    answers("y")

    conversation = assistant.Conversation(NoModel(), ToolRunner(three["paper"]["account_key"]))
    conversation.send("delete journal 260210-0900.2")

    assert first.exists() and not second.exists()


# ----------------------------------------------------------------- tool scope


def _runner(account):
    runner = ToolRunner(account["account_key"])
    runner.record_user_message(PLAN_TEXT)
    return runner


def test_no_tool_lets_the_model_choose_an_account():
    properties = {
        name for schema in TOOL_SCHEMAS for name in schema["function"]["parameters"]["properties"]
    }

    assert not properties & {"account", "account_id", "account_key", "account_type", "kind"}


def test_a_plan_uses_the_chats_balance_and_margin_cap(three, answers):
    answers("y")

    result = json.loads(_runner(three["us"]).run("plan_trade", PLAN))

    # Risk allows 12 contracts; 30% of 20,000 at 1,200 each allows 5.
    assert result["contracts"] == 5
    metadata = journals.load_journal(result["trade_id"])["metadata"]
    assert metadata["account_id"] == three["us"]["account_key"]
    assert metadata["account_type"] == "live-us"


def test_enter_does_not_save_to_a_live_account(three, answers):
    asked = answers("")

    result = json.loads(_runner(three["us"]).run("plan_trade", PLAN))

    assert result["declined"]
    assert journals.journal_paths() == []
    assert "LIVE · US? [y/N]" in asked[-1]


def test_enter_saves_to_a_paper_account(three, answers):
    answers("")

    assert json.loads(_runner(three["paper"]).run("plan_trade", PLAN))["journal"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("get_journal", {}),
        ("mark_not_taken", {}),
        (
            "close_trade",
            {"opening_price": 20000, "closing_price": 19950, "contracts": 1,
             "opening_time": "09:00", "closing_time": "09:30"},
        ),
    ],
)
def test_another_accounts_trade_cannot_be_reached(three, tool, arguments):
    path = _journal(three["twr"])
    original = path.read_bytes()

    result = _runner(three["us"]).run(tool, {"trade_id": "260210-0900", **arguments})

    assert "belongs to another account" in result
    assert path.read_bytes() == original


def test_an_unassigned_trade_cannot_be_changed(three):
    _journal()

    result = _runner(three["us"]).run("mark_not_taken", {"trade_id": "260210-0900"})

    assert "no account yet" in result


def test_lists_stats_and_status_are_one_accounts(three, capsys):
    _journal(three["us"], minute=1, net=100.0)
    _journal(three["twr"], minute=2, net=-80.0)
    _journal(minute=3, net=7.0)
    _journal(three["twr"], minute=4)
    runner = _runner(three["us"])

    listed = json.loads(runner.run("list_trades", {}))
    status = json.loads(runner.run("get_status", {}))
    runner.run("show_performance", {})

    assert [row["net_pnl"] for row in listed["trades"]] == [100.0]
    assert status["closed_trades"] == 1 and status["trades_waiting_to_close"] == []
    assert status["account"]["paper_or_live"] == "live"
    assert "Net result: +100.00 GBP" in capsys.readouterr().out


def test_a_balance_update_only_changes_the_chats_account(three, answers):
    answers("y")
    conversation = assistant.Conversation(NoModel(), ToolRunner(three["twr"]["account_key"]))

    conversation.send("my live-twr account is 4638 now")

    sizes = {a["label"]: a["account_size"] for a in accounts.list_accounts()}
    assert sizes == {"US": 20_000, "TWR": 4638, "Main": 10_000}


# ----------------------------------------------------------------------- chat


@pytest.mark.parametrize(
    ("here", "text"),
    [
        ("us", "my live-twr account is 4638 now"),
        ("us", "show performance for live-twr"),
        ("us", "how is TWR doing"),
        ("us", "what is my paper expectancy"),
        ("paper", "my live account is 20000 now"),
        ("twr", "show my US account"),
        ("twr", "show my live us stats"),
    ],
)
def test_words_about_another_account_change_nothing(three, here, text):
    before = accounts.list_accounts()

    reply = assistant.Conversation(NoModel(), ToolRunner(three[here]["account_key"])).send(text)

    assert "so I haven't done anything" in reply
    assert accounts.list_accounts() == before


@pytest.mark.parametrize(
    ("here", "text"),
    [
        ("paper", "long MES in the US session at 6800"),
        ("paper", "my paper account is 9000 now"),
        ("us", "my live account is 21000 now"),
        ("us", "my main worry is the stop"),
        ("us", "closed it at 10:00\n- should have done this on the paper account"),
        ("paper", "the main trend is down"),
        ("twr", "show my TWR performance"),
    ],
)
def test_ordinary_words_are_not_taken_for_another_account(three, here, text):
    found = accounts.list_accounts()

    assert account_scope.other_account_named(text, three[here], found) is None


@pytest.mark.parametrize(
    "text",
    [
        "what accounts I have?",
        "hi - can you tell me my current trades per account?",
        "is it live or paper account?",
        "compare paper and live",
    ],
)
def test_account_questions_are_answered_by_python(three, capsys, text):
    _journal(three["us"], minute=1, net=100.0)
    _journal(three["paper"], minute=2, net=7.0)

    assistant.Conversation(NoModel(), ToolRunner(three["us"]["account_key"])).send(text)

    shown = capsys.readouterr().out
    assert "LIVE · US  (this chat)" in shown and "PAPER · Main" in shown
    assert "+100.00" in shown and "+7.00" in shown and "107.00" not in shown


def test_figures_meant_for_another_account_are_not_remembered_here(three):
    runner = ToolRunner(three["us"]["account_key"])

    assistant.Conversation(NoModel(), runner).send("my live-twr account is 4638 now")

    assert "has not said" in runner.run("setup_account", {"account_size": 4638})


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("can I setup my live account?", True),
        ("add a paper account", True),
        ("open a new account", True),
        ("I want to make my account bigger", False),
        ("set up my account size", False),
        ("open a trade on my live account", False),
    ],
)
def test_requests_for_a_new_account(text, expected):
    assert account_scope.is_new_account_request(text) is expected


def test_a_chat_without_an_account_does_nothing(three):
    reply = assistant.Conversation(NoModel()).send("my account is 1 now")

    assert reply == assistant.CHOOSE_ACCOUNT


def test_asking_for_a_live_account_adds_one_and_keeps_the_chats(folder, answers):
    paper = _account("paper", "Main", size=5000)
    answers("live", "US", "GBP", "20000", "21000", "1", "30")
    conversation = assistant.Conversation(NoModel())

    reply = conversation.send("can I setup my live account?")

    assert "LIVE · US is set up" in reply
    assert conversation.runner.account_id == paper["account_key"]
    assert accounts.retrieve_active_account(paper["account_key"])["account_size"] == 5000


def test_the_model_is_told_which_account_this_is(three):
    class Model:
        def chat(self, messages, tools, response_format=None):
            self.system = messages[0]["content"]
            return {"content": "Hi"}

    model = Model()
    assistant.Conversation(model, ToolRunner(three["twr"]["account_key"])).send("hello")

    assert "This chat's account is LIVE · TWR, a live account" in model.system


# --------------------------------------------------------------- command line


PLAN_COMMAND = ["plan", "TEST", "--entry", "20000", "--stop", "20020", "--target", "19950",
                "--strategy", "S"]  # fmt: skip


def test_plan_command_refuses_to_guess_between_accounts(three, capsys):
    assert cli.main(PLAN_COMMAND) == 1

    assert "--account" in capsys.readouterr().err
    assert journals.journal_paths() == []


@pytest.mark.parametrize(("answer", "count"), [("", 0), ("y", 1)])
def test_plan_command_asks_before_saving_to_live(three, answers, answer, count):
    answers(answer)

    assert cli.main([*PLAN_COMMAND, "--account", "live-us"]) == 0

    assert len(journals.journal_paths()) == count


def test_stats_never_add_accounts_together(three, capsys):
    _journal(three["us"], minute=1, net=100.0)
    _journal(three["paper"], minute=2, net=7.0)

    assert cli.main(["stats"]) == 0

    shown = capsys.readouterr().out
    assert "+100.00" in shown and "+7.00" in shown and "+107.00" not in shown


def test_stats_filter_by_paper_works_whatever_the_old_spelling(three, capsys):
    _journal(three["paper"], minute=1, net=7.0, label="Paper trading / demo")
    _journal(three["us"], minute=2, net=100.0)

    assert cli.main(["stats", "--account-type", "paper"]) == 0

    shown = capsys.readouterr().out
    assert "+7.00" in shown and "LIVE" not in shown


def test_close_command_checks_the_account(three, capsys):
    _journal(three["us"])

    assert cli.main(["close", "260210-0900", "--account", "live-twr"]) == 1

    assert "another account" in capsys.readouterr().err


def test_plain_review_assigns_and_asks_about_no_label_without_a_default(three, answers):
    labelled = _journal(minute=1, label="live-us")
    blank = _journal(minute=2, label=None)
    # Accept the suggestion; Enter means nothing without a label; then pick the third account.
    asked = answers("", "", "3")

    after = account_setup.review()

    assert _owner(labelled) == three["us"]["account_key"]
    assert _owner(blank) == three["paper"]["account_key"]
    assert after.groups == []
    assert asked[-1] == "Number: "


def test_plain_review_says_what_was_kept_when_stopped(three, answers, monkeypatch):
    _journal(label=None)
    monkeypatch.setattr("builtins.input", lambda _="": (_ for _ in ()).throw(EOFError))

    with pytest.raises(account_setup.ReviewStopped, match="already given are saved"):
        account_setup.review()


def test_plain_chat_asks_which_account(three, answers, capsys):
    answers("2", "exit")

    assert cli.main([]) == 0

    assert "This chat is on LIVE · TWR" in capsys.readouterr().out


def test_choose_rejects_numbers_outside_the_list(answers):
    answers("0", "4", "2")

    assert prompts.choose("Pick", ["a", "b", "c"]) == 1


# ------------------------------------------------------------------------ app


def drive(script, size=(140, 44), seconds=0, client=None):
    app = AriaApp(client=client or NoModel(), loading_seconds=seconds)

    async def run():
        async with app.run_test(size=size) as pilot:

            async def until(condition):
                for _ in range(300):
                    await pilot.pause(0.02)
                    if condition():
                        return
                raise AssertionError(f"Timed out on {app.screen}")

            await script(app, pilot, until)

    asyncio.run(run())
    return app


def _ready(app, kind):
    """A pop-up focuses last when it mounts, so focus means it is ready for keys."""
    return isinstance(app.screen, kind) and app.focused is not None


async def _pick(app, pilot, option):
    for _ in range(300):
        if _ready(app, ChoiceDialog):
            break
        await pilot.pause(0.02)
    choices = app.screen.query_one("#choices", OptionList)
    choices.highlighted = choices.get_option_index(option)
    await pilot.press("enter")


def test_loading_screen_is_shown_and_any_key_skips_it(three):
    async def script(app, pilot, until):
        await until(lambda: isinstance(app.screen, LoadingScreen) and app.screen.found is not None)
        assert "journals read" in str(app.screen.query_one("#loading-steps", Static).render())
        await pilot.press("space")
        await until(lambda: not app.starting)

    drive(script, seconds=30)


def test_loading_screen_waits_when_a_file_cannot_be_read(three, folder):
    (folder / "my-trade.json").write_text("{}")

    async def script(app, pilot, until):
        await until(lambda: isinstance(app.screen, LoadingScreen) and app.screen.found is not None)
        await pilot.pause(0.3)
        assert isinstance(app.screen, LoadingScreen)
        assert "my-trade.json" in str(app.screen.query_one("#loading-steps", Static).render())
        await pilot.press("enter")
        await until(lambda: not app.starting)

    drive(script)


@pytest.mark.parametrize("size", [(140, 44), (100, 30), (80, 24)])
def test_first_run_creates_accounts_from_the_journals(folder, size):
    live = _journal(minute=1, label="live-us")
    blank = _journal(minute=2, label=None)

    async def script(app, pilot, until):
        await until(lambda: _ready(app, UserNameDialog))
        app.screen.query_one("#name", Input).value = "Sam"
        await pilot.press("enter")

        await until(lambda: _ready(app, ChoiceDialog))
        await pilot.press("enter")  # + New account: LIVE · US
        await until(lambda: _ready(app, AccountDialog))
        await pilot.pause()
        form = app.screen
        for selector in ("#kind", "#label", "#currency", "#start", "#size", "#risk", "#margin", "#save"):
            region = form.query_one(selector).region
            assert region.height and form.region.contains_region(region), selector
        assert form.query_one("#label", Input).value == "US"
        assert form.query_one("#size", Input).value == ""
        assert app.focused is form.query_one("#start", Input)
        form.query_one("#start", Input).value = "20000"
        form.query_one("#size", Input).value = "21000"
        form.query_one("#margin", Input).focus()
        await pilot.press("enter")

        await until(lambda: _ready(app, ChoiceDialog))
        await pilot.pause()
        assert app.screen.query_one("#choices", OptionList).highlighted is None
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, ChoiceDialog)  # Enter alone assigns nothing
        await _pick(app, pilot, accounts.list_accounts()[0]["account_key"])
        await until(lambda: not app.starting and len(app.screen_stack) == 1)
        await pilot.pause()
        assert "LIVE" in str(app.query_one("#account-badge", Static).render())

    drive(script, size=size)
    account, = accounts.list_accounts()
    assert (account["user_name"], account["account_size"]) == ("Sam", 21_000)
    assert _owner(live) == _owner(blank) == account["account_key"]


def test_not_now_leaves_files_alone_and_asks_again(three):
    path = _journal(label=None)
    original = path.read_bytes()

    async def script(app, pilot, until):
        await until(lambda: _ready(app, ChoiceDialog))
        await pilot.press("escape")
        await until(lambda: not app.starting and len(app.screen_stack) == 1)
        await pilot.pause()
        assert "UNASSIGNED 1" in str(app.query_one("#accounts", Static).render())

    drive(script)
    drive(script)
    assert path.read_bytes() == original


def test_review_one_by_one_can_split_a_group(three):
    first, second = _journal(minute=1, label=None), _journal(minute=2, label=None)

    async def script(app, pilot, until):
        await until(lambda: _ready(app, ChoiceDialog))
        screen = app.screen
        await _pick(app, pilot, "each")
        for key in (three["us"]["account_key"], "later"):
            await until(lambda: _ready(app, ChoiceDialog) and app.screen is not screen)
            screen = app.screen
            await pilot.pause()
            await _pick(app, pilot, key)
        await until(lambda: not app.starting)

    drive(script)
    assert _owner(first) == three["us"]["account_key"]
    assert _owner(second) is None


def test_old_chat_asks_for_an_account_and_forgets_mixed_figures(three):
    chat = chats.create_chat("Old")
    chat.transcript = [{"kind": "user", "text": "short at 20000"}]
    chat.history = [{"role": "user", "content": "short at 20000"}]
    chat.stated = {"numbers": [20000.0]}
    chats.save_chat(chat)

    async def script(app, pilot, until):
        await until(lambda: not app.starting)
        app.query_one(Composer).load_text("what accounts do I have?")
        await pilot.press("enter")
        await until(lambda: _ready(app, ChoiceDialog))
        await pilot.pause()
        await _pick(app, pilot, three["twr"]["account_key"])
        session = app.sessions[chat.chat_id]
        await until(lambda: len(session.chat.history) == 2 and not session.busy)
        assert session.chat.account_id == three["twr"]["account_key"]
        assert 20000 not in session.conversation.runner.stated()["numbers"]
        assert session.chat.transcript[0]["text"] == "short at 20000"
        assert session.chat.transcript[1]["kind"] == "notice"

    drive(script)
    assert chats.load_chats()[0][0].account_id == three["twr"]["account_key"]


def test_cancelling_the_account_question_keeps_the_message(three):
    async def script(app, pilot, until):
        await until(lambda: not app.starting)
        app.query_one(Composer).load_text("my account is 1 now")
        await pilot.press("enter")
        await until(lambda: _ready(app, ChoiceDialog))
        await pilot.press("escape")
        await until(lambda: len(app.screen_stack) == 1)
        assert app.query_one(Composer).text == "my account is 1 now"

    drive(script)


def test_a_waiting_save_stays_with_its_own_account(three):
    """Switching chats during a question must not move the save to the other account."""
    first = chats.create_chat("US chat", three["us"]["account_key"])
    second = chats.create_chat("Paper chat", three["paper"]["account_key"])

    async def script(app, pilot, until):
        await until(lambda: not app.starting)
        app._activate(first.chat_id)
        app.query_one(Composer).load_text("my account is 21000 now")
        await pilot.press("enter")
        session = app.sessions[first.chat_id]
        await until(lambda: session.question)
        assert session.question.no_by_default
        await pilot.press("f3")  # changing the account is refused while it waits
        await until(lambda: _ready(app, ChoiceDialog))
        await pilot.pause()
        await _pick(app, pilot, three["twr"]["account_key"])
        await until(lambda: len(app.screen_stack) == 1)
        assert session.chat.account_id == three["us"]["account_key"]
        app._activate(second.chat_id)
        await pilot.pause()
        assert "PAPER" in str(app.query_one("#account-badge", Static).render())
        app._activate(first.chat_id)
        app.query_one(Composer).load_text("y")
        await pilot.press("enter")
        await until(lambda: not session.busy)

    drive(script)
    sizes = {a["label"]: a["account_size"] for a in accounts.list_accounts()}
    assert sizes == {"US": 21_000, "TWR": 5000, "Main": 10_000}


def test_enter_declines_a_live_save_in_the_app(three):
    chat = chats.create_chat("US chat", three["us"]["account_key"])

    async def script(app, pilot, until):
        await until(lambda: not app.starting)
        app.query_one(Composer).load_text("my account is 1 now")
        await pilot.press("enter")
        session = app.sessions[chat.chat_id]
        await until(lambda: session.question)
        await pilot.press("enter")
        await until(lambda: not session.busy)
        assert any(entry["text"].endswith("[y/N] no") for entry in session.chat.transcript)

    drive(script)
    assert accounts.retrieve_active_account(three["us"]["account_key"])["account_size"] == 20_000


def test_new_chat_asks_for_its_account(three):
    chats.create_chat("US chat", three["us"]["account_key"])

    async def script(app, pilot, until):
        await until(lambda: not app.starting)
        await pilot.press("ctrl+n")
        await until(lambda: app.focused is not None and len(app.screen_stack) > 1)
        app.screen.query_one(Input).value = "Scalps"
        await pilot.press("enter")
        await until(lambda: _ready(app, ChoiceDialog))
        await pilot.pause()
        await _pick(app, pilot, three["twr"]["account_key"])
        await until(lambda: len(app.screen_stack) == 1)
        assert app.sessions[app.active_id].chat.account_id == three["twr"]["account_key"]

    drive(script)


def test_an_old_profile_without_journals_is_finished_not_guessed(folder):
    with database.get_conn() as conn:
        conn.execute(
            "INSERT INTO account_profiles (user_name, account_size, risk_fraction, leverage, "
            "account_currency, created_at, updated_at, last_confirmed_at) "
            "VALUES ('Sam', 5000, 0.01, 1, 'GBP', 'c', 'u', 'l')"
        )

    async def script(app, pilot, until):
        await until(lambda: _ready(app, SetupDialog))
        await pilot.pause()
        assert app.screen.query_one("#size", Input).value == "5000"
        assert app.screen.query_one("#kind", Input).value == ""

    drive(script)
    assert accounts.list_accounts() == []


# ------------------------------------------------------- found in manual testing


@pytest.mark.parametrize(
    "text",
    [
        "can you please analyse m trades?",
        "full analysis please",
        "analyze all of my trades",
        "how many trades do you have",
    ],
)
def test_analysis_requests_are_answered_by_python(text):
    assert assistant.is_report_request(text)


def test_the_model_cannot_invent_a_period(three, capsys):
    _journal(three["paper"], net=7.0)
    runner = ToolRunner(three["paper"]["account_key"])
    runner.record_user_message("show me everything")

    runner.run("show_performance", {"period": "last 30 days"})

    assert "PAPER · Main, All trades" in capsys.readouterr().out


@pytest.mark.parametrize(
    "claim",
    ["I've reset the analysis.", "I have removed the account.", "It has been deleted."],
)
def test_a_false_claim_of_a_reset_is_corrected(three, claim):
    class Model:
        def chat(self, *args, **kwargs):
            return {"content": claim}

    conversation = assistant.Conversation(Model(), ToolRunner(three["paper"]["account_key"]))

    assert conversation.send("tidy up please").endswith(assistant.NOT_CHANGED_NOTE)


def test_an_unknown_command_never_reaches_the_model(three):
    conversation = assistant.Conversation(NoModel(), ToolRunner(three["paper"]["account_key"]))

    assert conversation.send("/frobnicate") == assistant.UNKNOWN_COMMAND


# -------------------------------------------------------------- start balance


@pytest.mark.parametrize(
    ("start", "now", "change", "words"),
    [
        (20_000, 21_000, 1000, "earned +1,000.00 GBP (+5.00%)"),
        (5000, 4638, -362, "lost -362.00 GBP (-7.24%)"),
        (10_000, 10_020.58, 20.58, "earned +20.58 GBP (+0.21%)"),
        (10_000, 10_000, 0, "unchanged +0.00 GBP (+0.00%)"),
        (None, 10_000, None, "no start balance set"),
    ],
)
def test_earned_or_lost_is_measured_from_the_start_balance(folder, start, now, change, words):
    account = accounts.create_account(
        account_size=now, risk_fraction=0.01, leverage=1, account_currency="GBP",
        kind="paper", max_margin_fraction=0.5, start_balance=start,
    )

    assert accounts.change_since_start(account) == change
    assert accounts.change_text(account) == words


@pytest.mark.parametrize("value", [0, -1, float("nan"), True])
def test_bad_start_balances_are_refused(three, value):
    with pytest.raises(ValueError):
        accounts.update_account(start_balance=value, account_key=three["us"]["account_key"])


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("my start balance is 5000", {"start_balance": "5000"}),
        ("starting balance was £20,000", {"start_balance": "20000"}),
        ("start balance = 10000", {"start_balance": "10000"}),
        ("my account started with 5000", {"start_balance": "5000"}),
        ("my starting balance is 5k", {}),
        ("starting long at 6800", {}),
    ],
)
def test_a_start_balance_never_overwrites_the_balance_now(text, expected):
    assert assistant.saved_details_update(text) == expected


def test_start_balance_can_be_set_in_chat(three, answers):
    answers("y")
    key = three["twr"]["account_key"]

    assistant.Conversation(NoModel(), ToolRunner(key)).send("my start balance is 6000")

    account = accounts.retrieve_active_account(key)
    assert (account["start_balance"], account["account_size"]) == (6000, 5000)
