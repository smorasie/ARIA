"""Updating the balance after a close. All values are synthetic."""

import sqlite3

import pytest

from aria import account_repository as accounts
from aria import console, prompts
from aria.local import database

BEFORE_SETUP = "2020-01-01T10:00Z"
AFTER_SETUP = "2099-01-01T10:00Z"


class Answers(console.Console):
    def __init__(self, *values):
        self.values, self.asked, self.shown = list(values), [], []

    def show(self, text):
        self.shown.append(text)

    def ask(self, question):
        self.asked.append(question)
        value = self.values.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value() if callable(value) else value


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "aria.db")
    database.initialize_database("personal")

    def make(kind="paper", size=10_000):
        return accounts.create_account(
            account_size=size, start_balance=size, risk_fraction=0.01, leverage=1,
            account_currency="GBP", kind=kind, max_margin_fraction=0.5,
        )

    return make


def offer(made, *values, net=235.0, closed_at=AFTER_SETUP, currency="GBP"):
    screen = Answers(*values)
    closed = {
        "result": {"net_pnl": net},
        "execution": {"closed_at": closed_at},
        "instrument": {"account_currency": currency},
    }
    with console.use(screen):
        prompts.offer_balance_update(made["account_key"], closed)
    return screen, accounts.retrieve_active_account(made["account_key"])


@pytest.mark.parametrize(
    ("kind", "closed_at", "answer", "size"),
    [
        ("paper", AFTER_SETUP, "", 10_235),
        ("paper", AFTER_SETUP, "n", 10_000),
        ("live", AFTER_SETUP, "", 10_000),
        ("live", AFTER_SETUP, "y", 10_235),
        ("paper", BEFORE_SETUP, "", 10_000),  # may already be in the balance
        ("paper", BEFORE_SETUP, "y", 10_235),
        ("live", BEFORE_SETUP, "", 10_000),
    ],
)
def test_the_answer_and_safe_defaults_decide(account, kind, closed_at, answer, size):
    screen, saved = offer(account(kind), answer, closed_at=closed_at)

    assert saved["account_size"] == size
    assert "10,000.00 → 10,235.00 GBP (+235.00)" in screen.asked[0]


def test_a_loss_reduces_the_balance_to_the_penny(account):
    _, saved = offer(account(size=10_020.58), "y", net=-90.3)

    assert saved["account_size"] == 9930.28
    assert accounts.change_since_start(saved) == -90.3


def test_an_automatic_update_is_not_the_user_stating_the_balance(account):
    made = account()

    _, saved = offer(made, "y")

    assert saved["last_confirmed_at"] == made["last_confirmed_at"]


def test_two_closes_both_count(account):
    made = account()

    offer(made, "y", net=100)
    _, saved = offer(made, "y", net=-30)

    assert saved["account_size"] == 10_070


def test_a_balance_changed_while_waiting_is_shown_again(account):
    made = account()

    def change_then_yes():
        accounts.update_account(account_size=9000, account_key=made["account_key"])
        return "y"

    screen, saved = offer(made, change_then_yes, "y")

    assert "9,000.00 → 9,235.00" in screen.asked[1]
    assert saved["account_size"] == 9235


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"net": -10_000}, "would leave"),
        ({"net": -12_000}, "would leave"),
        ({"currency": "USD"}, "result is in USD"),
    ],
)
def test_impossible_updates_are_explained_without_asking(account, changes, message):
    screen, saved = offer(account(), **changes)

    assert not screen.asked and message in screen.shown[-1]
    assert saved["account_size"] == 10_000


def test_break_even_asks_nothing(account):
    screen, _ = offer(account(), net=0)

    assert not screen.asked


@pytest.mark.parametrize("stop", [EOFError(), KeyboardInterrupt()])
def test_cancelling_says_the_trade_is_still_saved(account, stop):
    screen, saved = offer(account(), stop)

    assert screen.shown[-1] == "The trade is saved. The balance was not changed."
    assert saved["account_size"] == 10_000


def test_a_database_error_does_not_hide_the_saved_close(account, monkeypatch):
    made = account()

    def locked(**_fields):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(accounts, "update_account", locked)

    screen, _ = offer(made, "y")

    assert "The trade is saved, but" in screen.shown[-1]
