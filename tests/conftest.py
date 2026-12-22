from datetime import datetime, timezone
from pathlib import Path

import pytest

from aria import agents, chats, cli
from aria import journal as journals
from aria.local import database


@pytest.fixture(autouse=True)
def run_from_project_folder(monkeypatch):
    """ARIA only runs inside its folder, wherever the tests are started from."""
    monkeypatch.chdir(Path(__file__).parents[1])


@pytest.fixture(autouse=True)
def keep_tests_out_of_the_real_app(monkeypatch, tmp_path):
    """Never open the app or touch the user's chats, even with ``pytest -s``."""
    monkeypatch.setattr(cli, "_in_terminal", lambda: False)
    monkeypatch.setattr(chats, "CHATS_DIR", tmp_path / "chats")


@pytest.fixture(autouse=True)
def keep_tests_out_of_real_data(monkeypatch, tmp_path):
    """A test that forgets its workspace must never migrate or edit the user's records."""
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "default" / "aria.sqlite3")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path / "default")


@pytest.fixture(autouse=True)
def keep_tests_away_from_real_agents(monkeypatch, tmp_path):
    """Never offer, start or read the real Claude Code or Codex in a test."""
    monkeypatch.setattr(agents, "installed", lambda: [])
    monkeypatch.setattr(agents, "AGENTS_PATH", tmp_path / "settings" / "agents.json")
    monkeypatch.setattr(agents, "_OLD_AGENTS_PATH", tmp_path / "agents.json")
    monkeypatch.setattr(agents, "WORKSPACE_DIR", tmp_path / "agent-workspace")
    monkeypatch.setattr(agents, "REVIEWS_DIR", tmp_path / "reviews")
    monkeypatch.setattr(
        agents, "_run", lambda *a, **k: pytest.fail("A test tried to start a real agent")
    )


@pytest.fixture(autouse=True)
def late_in_the_day(monkeypatch):
    """Tests close today's trades at fixed times, which must never be in the future."""
    monkeypatch.setattr(
        journals, "now", lambda: datetime.now(timezone.utc).replace(hour=23, minute=59)
    )
