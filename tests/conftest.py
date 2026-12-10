from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def run_from_project_folder(monkeypatch):
    """ARIA only runs inside its folder, wherever the tests are started from."""
    monkeypatch.chdir(Path(__file__).parents[1])
