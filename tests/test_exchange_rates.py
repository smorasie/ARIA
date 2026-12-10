from datetime import datetime, timedelta, timezone

import pytest

from aria import exchange_rates as rates
from aria.local import database

NOW = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def personal_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "rates.sqlite3")
    database.initialize_database("personal")


def test_save_replaces_the_previous_rate(personal_database):
    rates.save_rate("eur", "gbp", 0.8, now=NOW)
    rates.save_rate("EUR", "GBP", 0.9, now=NOW + timedelta(hours=1))

    record = rates.get_rate("EUR", "GBP")
    assert record["home_per_unit"] == 0.9
    assert len(rates.list_rates("GBP")) == 1


def test_unknown_rate_is_none_and_not_fresh(personal_database):
    assert rates.get_rate("EUR", "GBP") is None
    assert rates.is_fresh(None) is False


def test_rates_are_kept_per_home_currency(personal_database):
    rates.save_rate("EUR", "GBP", 0.8, now=NOW)

    assert rates.get_rate("EUR", "USD") is None


@pytest.mark.parametrize(
    ("age", "fresh"),
    [
        (timedelta(0), True),
        (timedelta(hours=11, minutes=59), True),
        (timedelta(hours=12), True),
        (timedelta(hours=12, seconds=1), False),
        (timedelta(days=3), False),
        (timedelta(hours=-1), False),  # a rate dated in the future can't be trusted
    ],
)
def test_freshness_limit_is_twelve_hours(personal_database, age, fresh):
    rates.save_rate("EUR", "GBP", 0.8, now=NOW)
    record = rates.get_rate("EUR", "GBP")

    assert rates.is_fresh(record, now=NOW + age) is fresh


@pytest.mark.parametrize(
    ("currency", "home", "rate", "message"),
    [
        ("EUR", "GBP", 0, "greater than zero"),
        ("EUR", "GBP", -1, "greater than zero"),
        ("EUR", "GBP", float("nan"), "greater than zero"),
        ("EUR", "GBP", True, "greater than zero"),
        ("EURO", "GBP", 0.8, "three-letter"),
        ("GBP", "GBP", 1, "home currency"),
    ],
)
def test_invalid_rates_are_rejected(personal_database, currency, home, rate, message):
    with pytest.raises(ValueError, match=message):
        rates.save_rate(currency, home, rate, now=NOW)


@pytest.mark.parametrize(
    ("instrument", "home", "expected"),
    [
        ({"instrument_type": "futures", "quote_currency": "EUR"}, "GBP", ["EUR"]),
        ({"instrument_type": "futures", "quote_currency": "GBP"}, "GBP", []),
        (
            {"instrument_type": "forex", "base_currency": "USD", "quote_currency": "EUR"},
            "GBP",
            ["USD", "EUR"],
        ),
        (
            {"instrument_type": "forex", "base_currency": "GBP", "quote_currency": "JPY"},
            "GBP",
            ["JPY"],
        ),
    ],
)
def test_required_currencies(instrument, home, expected):
    assert rates.required_currencies(instrument, home) == expected
