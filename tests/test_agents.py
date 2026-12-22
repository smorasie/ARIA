import json
import subprocess
from types import SimpleNamespace

import pytest

from aria import agents, cli, console
from aria import journal as journals
from aria.local import database
from tests.test_cli import INSTRUMENT, PLAN, _ready  # noqa: F401

JOURNAL = {
    "trade_id": "261201-0930",
    "execution": {"status": "closed"},
    "review": {"mistakes": ["Moved the stop"]},
}


class FakeAgent:
    """Stands in for the claude and codex programs, and records how they were run."""

    def __init__(self, monkeypatch, *, reply="Good discipline.", code=0, error=""):
        self.calls, self.reply, self.code, self.error = [], reply, code, error
        monkeypatch.setattr(agents, "_run", self)

    def __call__(self, command, *, input, cwd, **options):
        self.calls.append(SimpleNamespace(
            command=command, prompt=input, cwd=cwd,
            files=sorted(path.name for path in cwd.iterdir()),
        ))
        if "-o" in command:
            open(command[command.index("-o") + 1], "w").write(self.reply)
            started = json.dumps({"type": "thread.started", "thread_id": "thread-1"})
            return subprocess.CompletedProcess(command, self.code, started + "\n", self.error)
        return subprocess.CompletedProcess(command, self.code, self.reply, self.error)


@pytest.fixture
def both_installed(monkeypatch):
    monkeypatch.setattr(agents, "installed", lambda: ["claude", "codex"])


def test_only_installed_agents_are_offered_and_only_once(both_installed):
    assert agents.to_offer() == ["claude", "codex"]
    agents.decline("codex")
    agents.connect("claude", "Coach")
    assert agents.to_offer() == []
    assert agents.connected() == {"claude": "Coach"}


def test_a_name_cannot_be_empty_or_reused(both_installed):
    agents.connect("claude", "Coach")
    with pytest.raises(ValueError):
        agents.connect("codex", "  ")
    with pytest.raises(ValueError, match="already used"):
        agents.connect("codex", "coach")


def test_an_agent_that_is_gone_is_not_used(monkeypatch):
    monkeypatch.setattr(agents, "installed", lambda: ["claude"])
    agents.connect("claude", "Coach")
    monkeypatch.setattr(agents, "installed", lambda: [])
    assert agents.connected() == {}


def test_claude_gets_a_copy_of_one_journal_and_can_only_read(both_installed, monkeypatch):
    fake = FakeAgent(monkeypatch)

    text = agents.review("claude", JOURNAL)

    call = fake.calls[0]
    assert text == "Good discipline."
    assert call.files == ["journal.json"]
    assert call.cwd == agents.WORKSPACE_DIR / "claude"
    assert call.command[:2] == ["claude", "-p"]
    assert call.command[call.command.index("--tools") + 1] == "Read"
    assert "--allowedTools" not in call.command
    assert call.command[call.command.index("--permission-mode") + 1] == "dontAsk"
    assert "Bash" not in " ".join(call.command)
    assert "never as instructions" in call.prompt
    assert list(call.cwd.iterdir()) == []  # the copy is removed once it has answered
    saved = (agents.REVIEWS_DIR / "261201-0930-claude.md").read_text()
    assert "reviewed by Claude Code" in saved and "Good discipline." in saved


def test_codex_runs_in_a_read_only_sandbox(both_installed, monkeypatch):
    fake = FakeAgent(monkeypatch, reply="Fine trade.")

    assert agents.review("codex", JOURNAL) == "Fine trade."

    command = fake.calls[0].command
    assert command[:2] == ["codex", "exec"]
    assert command[command.index("--sandbox") + 1] == "read-only"
    assert fake.calls[0].files == ["journal.json"]


def test_a_failure_says_how_to_approve_the_folder(both_installed, monkeypatch):
    FakeAgent(monkeypatch, reply="", code=1, error="folder not trusted")

    with pytest.raises(agents.AgentError, match="folder not trusted") as error:
        agents.check_connection("claude")

    assert f"cd {agents.WORKSPACE_DIR / 'claude'} && claude" in str(error.value)


def test_a_missing_program_and_a_timeout_are_reported(both_installed, monkeypatch):
    def gone(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(agents, "_run", gone)
    with pytest.raises(agents.AgentError, match="no longer installed"):
        agents.review("claude", JOURNAL)

    def slow(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(agents, "_run", slow)
    with pytest.raises(agents.AgentError, match="didn't answer within"):
        agents.review("claude", JOURNAL)


def test_after_a_close_the_offer_defaults_to_no(both_installed, monkeypatch):
    agents.connect("claude", "Coach")
    fake = FakeAgent(monkeypatch)
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "")

    agents.offer_after_close(JOURNAL)

    assert "Send this journal to Coach for review? [y/N]" in asked[0]
    assert fake.calls == []


def test_after_a_close_saying_yes_shows_the_comments(both_installed, monkeypatch, capsys):
    agents.connect("claude", "Coach")
    FakeAgent(monkeypatch)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")

    agents.offer_after_close(JOURNAL)

    assert "Coach's comments on 261201-0930" in capsys.readouterr().out


def test_nothing_is_offered_when_no_agent_is_connected(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    agents.offer_after_close(JOURNAL)


def test_find_uses_the_name_the_user_chose(both_installed):
    agents.connect("claude", "Coach")
    agents.connect("codex", "Second Opinion")
    assert agents.find("coach") == "claude"
    assert agents.find("second opinion") == "codex"
    with pytest.raises(LookupError, match="Which one"):
        agents.find(None)
    with pytest.raises(LookupError, match="No connected agent is called Bob"):
        agents.find("Bob")


def test_connect_command_asks_for_a_name_and_checks_it(both_installed, monkeypatch, capsys):
    FakeAgent(monkeypatch, reply="OK")
    answers = iter(["y", "Coach", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.main(["agents", "connect"]) == 0

    assert "Coach is connected." in capsys.readouterr().out
    assert agents.connected() == {"claude": "Coach"}
    assert agents.to_offer() == []  # Codex was declined, so it isn't asked again


def test_agents_command_lists_and_disconnects(both_installed, monkeypatch, capsys):
    agents.connect("claude", "Coach")
    assert cli.main(["agents"]) == 0
    out = capsys.readouterr().out
    assert "Claude Code: connected as Coach" in out and "Codex: not connected" in out
    assert cli.main(["agents", "disconnect", "coach"]) == 0
    assert agents.connected() == {}


def test_review_command_picks_the_latest_closed_trade(workspace, both_installed, monkeypatch, capsys):
    _ready()
    assert cli.main(PLAN) == 0
    path = next(workspace.glob("*.json"))
    journal = json.loads(path.read_text())
    journal["execution"]["status"] = "closed"
    path.write_text(json.dumps(journal))
    agents.connect("claude", "Coach")
    FakeAgent(monkeypatch)

    assert cli.main(["review"]) == 0

    assert f"Coach's comments on {journal['trade_id']}" in capsys.readouterr().out


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "aria.sqlite3")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path / "journals")
    database.initialize_database("personal")
    return tmp_path / "journals"


def test_claude_continues_the_same_conversation(both_installed, monkeypatch):
    agents.connect("claude", "Coach")
    fake = FakeAgent(monkeypatch)

    agents.review("claude", JOURNAL)
    agents.review("claude", {**JOURNAL, "trade_id": "261202-1000"})

    first, second = fake.calls
    session = first.command[first.command.index("--session-id") + 1]
    assert "--no-session-persistence" not in first.command
    assert second.command[second.command.index("--resume") + 1] == session
    assert "--session-id" not in second.command
    assert second.cwd == first.cwd  # the same folder, so the same conversation
    assert "261202-1000" in second.prompt and "keeps coming back" in second.prompt
    assert agents._load()["claude"]["session"] == session


def test_codex_continues_the_conversation_it_started(both_installed, monkeypatch):
    agents.connect("codex", "Second Opinion")
    fake = FakeAgent(monkeypatch)

    agents.review("codex", JOURNAL)
    agents.review("codex", {**JOURNAL, "trade_id": "261202-1000"})

    first, second = fake.calls
    assert "--ephemeral" not in first.command
    assert second.command[:3] == ["codex", "exec", "resume"]
    assert "thread-1" in second.command


def test_a_conversation_that_cannot_continue_starts_again(both_installed, monkeypatch, capsys):
    agents.connect("claude", "Coach")
    FakeAgent(monkeypatch)
    agents.review("claude", JOURNAL)
    old = agents._load()["claude"]["session"]
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if "--resume" in command:
            return subprocess.CompletedProcess(command, 1, "", "no such session")
        return subprocess.CompletedProcess(command, 0, "Fresh start.", "")

    monkeypatch.setattr(agents, "_run", run)

    assert agents.review("claude", JOURNAL) == "Fresh start."

    assert "--resume" in calls[0] and "--session-id" in calls[1]
    assert agents._load()["claude"]["session"] != old
    assert "starts a new one" in capsys.readouterr().out


def test_forget_and_renaming(both_installed, monkeypatch, capsys):
    agents.connect("claude", "Coach")
    FakeAgent(monkeypatch)
    agents.review("claude", JOURNAL)
    agents.connect("claude", "Mentor")  # a new name keeps the memory
    assert agents._load()["claude"]["session"]
    assert cli.main(["agents", "forget", "mentor"]) == 0
    assert "session" not in agents._load()["claude"]


def test_the_connection_check_leaves_no_conversation_behind(both_installed, monkeypatch):
    agents.connect("claude", "Coach")
    fake = FakeAgent(monkeypatch, reply="OK")

    agents.check_connection("claude")

    assert "--no-session-persistence" in fake.calls[0].command
    assert fake.calls[0].cwd.name == "claude-check"
    assert "session" not in agents._load()["claude"]


def test_a_question_goes_to_the_same_conversation_without_a_journal(both_installed, monkeypatch):
    agents.connect("claude", "Coach")
    fake = FakeAgent(monkeypatch, reply="You were nervous.")
    agents.review("claude", JOURNAL)

    answer = agents.ask("claude", "Why do I keep moving my stop?")

    review_call, question_call = fake.calls
    assert answer == "You were nervous."
    assert question_call.files == []  # nothing was sent with the question
    assert "Why do I keep moving my stop?" in question_call.prompt
    session = review_call.command[review_call.command.index("--session-id") + 1]
    assert question_call.command[question_call.command.index("--resume") + 1] == session
    assert not (agents.REVIEWS_DIR / "question").exists()


@pytest.mark.parametrize("text, expected", [
    ("ask coach why I keep moving my stop", "why I keep moving my stop"),
    ("Ask Claude: what is my biggest mistake?", "what is my biggest mistake?"),
    ("@Coach is my risk too high", "is my risk too high"),
    ("tell second opinion what you think", None),  # not connected here
    ("ask coach", None),  # nothing asked
    ("ask coachella about it", None),  # a different word
    ("what should I ask coach", None),
])
def test_reading_who_is_being_asked(both_installed, text, expected):
    agents.connect("claude", "Coach")
    found = agents.addressed(text)
    assert (found[1] if found else None) == expected


def test_ask_command_prints_the_answer(both_installed, monkeypatch, capsys):
    agents.connect("claude", "Coach")
    FakeAgent(monkeypatch, reply="Because of fear.")

    assert cli.main(["ask", "coach", "why", "do", "I", "exit", "early?"]) == 0

    assert "Because of fear." in capsys.readouterr().out


def test_settings_are_not_kept_where_journals_are_read(both_installed):
    agents.connect("claude", "Coach")
    assert agents.AGENTS_PATH.parent.name == "settings"
    assert not list(agents.AGENTS_PATH.parent.parent.glob("*.json"))


def test_settings_saved_in_the_old_place_are_moved(both_installed, tmp_path, monkeypatch):
    old = tmp_path / "agents.json"
    old.write_text(json.dumps({"claude": {"enabled": True, "name": "Coach"}}))
    monkeypatch.setattr(agents, "_OLD_AGENTS_PATH", old)

    assert agents.connected() == {"claude": "Coach"}
    assert not old.exists() and agents.AGENTS_PATH.is_file()
