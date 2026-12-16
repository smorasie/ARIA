"""First-run setup, remembered details, the weekly reminder and the folder limit."""

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from aria import account_repository as accounts
from aria import assistant, cli, prompts
from aria import journal as journals
from aria import paths
from aria.local import database
from aria.tools import TOOL_SCHEMAS, ToolRunner

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db" / "aria.sqlite3")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path / "journals")
    database.initialize_database("personal")
    return tmp_path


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


def _account(**overrides):
    values = dict(
        account_size=10_000,
        risk_fraction=0.01,
        leverage=1,
        account_currency="GBP",
        user_name="Sam",
        kind="paper",
        max_margin_fraction=0.5,
    )
    values.update(overrides)
    return accounts.create_account(**values)


def _age_account(days):
    stamp = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with database.get_conn() as conn:
        conn.execute("UPDATE account_profiles SET last_confirmed_at = ?", (stamp,))


class EchoModel:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, messages, tools, response_format=None):
        self.seen.append(json.loads(json.dumps(messages)))
        return self.replies.pop(0)


def test_first_run_asks_for_everything_then_chat_opens(workspace, answers, capsys):
    answers("Sam", "paper", "gbp", "10000", "1", "", "exit")

    assert cli.main([]) == 0

    saved = accounts.retrieve_active_account()
    assert saved["user_name"] == "Sam"
    assert saved["account_currency"] == "GBP"
    assert saved["account_size"] == 10_000
    assert saved["risk_fraction"] == 0.01
    output = capsys.readouterr().out
    assert "You're all set, Sam" in output
    assert "Hi Sam." in output


def test_first_run_asks_again_after_bad_answers(workspace, answers, capsys):
    answers("", "Sam", "paper", "pounds", "GBP", "abc", "-5", "10000", "0", "150", "1%", "", "exit")

    assert cli.main([]) == 0

    output = capsys.readouterr().out
    assert "Please enter a name" in output
    assert "three-letter" in output
    assert "greater than zero" in output
    assert "at most 100" in output
    assert accounts.retrieve_active_account()["risk_fraction"] == 0.01


def test_cancelling_first_run_saves_nothing(workspace, monkeypatch, capsys):
    pending = ["Sam", "GBP"]

    def fake_input(_prompt=""):
        if not pending:
            raise EOFError
        return pending.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)

    assert cli.main([]) == 1

    assert accounts.retrieve_active_account() is None


def test_large_account_size_reaches_the_model_exactly(workspace):
    _account(account_size=1_234_567)
    model = EchoModel({"content": "Hi"})

    assistant.Conversation(model).send("hello")

    assert "account size: 1234567." in model.seen[0][0]["content"]


def test_second_run_asks_nothing_and_details_reach_the_model(workspace, answers, capsys):
    _account()
    answers("exit")

    assert cli.main([]) == 0

    output = capsys.readouterr().out
    assert "Hi Sam." in output
    assert "Welcome to ARIA" not in output
    model = EchoModel({"content": "Hi"})
    assistant.Conversation(model).send("hello")
    system = model.seen[0][0]["content"]
    assert "The user's name: Sam" in system
    assert "home currency: GBP" in system
    assert "account size: 10000" in system


def test_commands_without_an_account_point_to_setup(workspace, answers, capsys):
    assert cli.main(["plan", "TEST", "--entry", "1", "--stop", "2", "--target", "0.5"]) == 1

    assert "Run aria to set up" in capsys.readouterr().err


def test_setup_command_can_change_the_name(workspace, answers, capsys):
    _account()

    assert cli.main(["setup", "--name", "Alex"]) == 0

    assert accounts.retrieve_active_account()["user_name"] == "Alex"


def test_chat_really_saves_a_new_account_size_without_the_model(workspace, answers, capsys):
    # A real model replied "Your account size is 8500" here without saving anything.
    _account()
    _age_account(days=3)
    before = accounts.retrieve_active_account()["last_confirmed_at"]
    answers("y")
    model = EchoModel()  # any model call would fail: it has no replies
    conversation = assistant.Conversation(model)

    reply = conversation.send("My account is 12,500 now")

    assert reply == "Done, I'll remember that."
    assert "Account size: 12500" in capsys.readouterr().out
    saved = accounts.retrieve_active_account()
    assert saved["account_size"] == 12_500
    assert saved["user_name"] == "Sam"
    assert saved["last_confirmed_at"] > before
    # The next message tells the model the new size.
    model.replies.append({"content": "OK"})
    conversation.send("thanks")
    assert "account size: 12500" in model.seen[-1][0]["content"]


def test_declining_an_update_changes_nothing(workspace, answers):
    _account()
    answers("n")

    reply = assistant.Conversation(EchoModel()).send("my balance is 500")

    assert "left your details" in reply
    assert accounts.retrieve_active_account()["account_size"] == 10_000


def test_invalid_update_is_reported_honestly(workspace, answers):
    _account()
    answers("y")

    reply = assistant.Conversation(EchoModel()).send("my account is 0 now")

    assert reply.startswith("I couldn't save that")
    assert accounts.retrieve_active_account()["account_size"] == 10_000


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("my account is 8500 now", {"account_size": "8500"}),
        ("account size is now 9,000", {"account_size": "9000"}),
        ("My balance is £8750.50", {"account_size": "8750.50"}),
        ("update my account to 9100", {"account_size": "9100"}),
        ("my account has gone to 9200", {"account_size": "9200"}),
        ("I withdrew some money, so I'm sitting at 7500 now", {"account_size": "7500"}),
        ("deposited 500, I have 9,500 now", {"account_size": "9500"}),
        ("took out 1000 which leaves me with 6000", {"account_size": "6000"}),
        ("I'm risking 2 percent now", {"risk_percent": "2"}),
        ("change my risk to 0.5%", {"risk_percent": "0.5"}),
        ("change my home currency to EUR", {"home_currency": "EUR"}),
        ("my name is Alex", {"user_name": "Alex"}),
        (
            "my account is 8000 and I risk 1 percent",
            {"account_size": "8000", "risk_percent": "1"},
        ),
    ],
)
def test_statements_that_update_saved_details(text, expected):
    assert assistant.saved_details_update(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "what's my account size?",
        "how much is my account",
        "is my account 9000",
        "what if my account is 9000",
        "my account lost 200 today",
        "I'm sitting at 20000 on TEST, waiting for a break",
        "I withdrew 500 yesterday",
        "my account is 12k",
        "Thinking of shorting TEST at 20000, stop 20020, target 19950",
        "closed it at 19960 at 09:40, I risked too much",
        "hello",
    ],
)
def test_other_messages_are_not_updates(text):
    assert assistant.saved_details_update(text) == {}


@pytest.mark.parametrize(
    ("age", "asks"),
    [
        (timedelta(days=6, hours=23), False),
        (timedelta(days=7), True),
        (timedelta(days=30), True),
    ],
)
def test_reminder_starts_at_one_week(workspace, answers, capsys, age, asks):
    account = _account()
    account["last_confirmed_at"] = (NOW - age).isoformat()
    if asks:
        answers("")

    prompts.remind_if_account_is_old(account, now=NOW)

    assert ("since your account size" in capsys.readouterr().out) is asks


def test_reminder_updates_size_and_stops_asking(workspace, answers, capsys):
    _account()
    _age_account(days=8)
    answers("abc", "-1", "12,500", "exit")

    assert cli.main([]) == 0

    assert "8 days" in capsys.readouterr().out
    saved = accounts.retrieve_active_account()
    assert saved["account_size"] == 12_500
    answers("exit")  # would fail on any extra question
    assert cli.main([]) == 0


def test_pressing_enter_keeps_size_and_resets_the_week(workspace, answers):
    _account()
    _age_account(days=8)
    answers("", "exit")

    assert cli.main([]) == 0

    assert accounts.retrieve_active_account()["account_size"] == 10_000
    answers("exit")
    assert cli.main([]) == 0


def test_plan_also_reminds(workspace, answers):
    _account()
    _age_account(days=8)
    assert cli.main(["instrument", "add", "TEST", "--name", "T", "--quote-currency", "GBP",
                     "--multiplier", "1", "--tick-size", "1", "--margin", "100"]) == 0  # fmt: skip
    answers("20000", "")  # new size, then no strategy

    code = cli.main(["plan", "TEST", "--entry", "100", "--stop", "110", "--target", "70"])

    assert code == 0
    assert accounts.retrieve_active_account()["account_size"] == 20_000


def test_seed_style_timestamp_without_timezone_is_understood(workspace, answers):
    account = _account()
    account["last_confirmed_at"] = "2026-03-01 09:00:00"
    answers("")

    prompts.remind_if_account_is_old(account, now=NOW)


# ------------------------------------------------------------------ folder limit


def test_aria_refuses_to_run_outside_its_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    assert cli.main(["instrument", "list"]) == 1

    assert "only runs inside its folder" in capsys.readouterr().err


def test_aria_runs_from_a_subfolder(workspace, answers, monkeypatch):
    monkeypatch.chdir(paths.PROJECT_ROOT / "docs")

    assert cli.main(["instrument", "list"]) == 0


def test_a_folder_with_a_similar_name_does_not_count(tmp_path):
    with pytest.raises(paths.OutsideProjectError):
        paths.require_project_folder(tmp_path / "aria")


def test_all_data_lives_inside_the_project():
    assert paths.PROJECT_ROOT in paths.DATA_DIR.parents
    # Fresh values, because the fixtures in other tests replace the module's.
    assert paths.DATA_DIR.name == "user"


def test_database_and_journals_default_to_the_project():
    # A new process, because fixtures in other tests replace these values.
    code = (
        "from aria.local import database; from aria import journal, paths;"
        "print(database.DB_PATH == paths.DATA_DIR / 'aria.db',"
        " journal.JOURNAL_DIR == paths.DATA_DIR)"
    )
    output = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout

    assert output.split() == ["True", "True"]


def test_the_model_has_no_way_to_name_a_file_or_folder():
    names = {
        name
        for schema in TOOL_SCHEMAS
        for name in schema["function"]["parameters"]["properties"]
    }

    assert not names & {"path", "file", "filename", "folder", "directory", "url", "command"}


@pytest.mark.parametrize(
    "trade_id", ["../../secret", "/etc/passwd", "261201-0930/../../x", "*", "?????? -????"]
)
def test_journal_tool_cannot_read_outside_journals(workspace, trade_id):
    result = json.loads(ToolRunner().run("get_journal", {"trade_id": trade_id}))

    assert "Trade ID must look like" in result["error"]


def test_chat_only_talks_to_this_machine():
    assert assistant.OLLAMA_URL == "http://localhost:11434"
