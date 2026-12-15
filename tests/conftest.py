from pathlib import Path

import pytest

from aria import chats, cli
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
