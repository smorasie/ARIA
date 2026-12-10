import pytest

from aria import instrument_repository as instruments
from aria.local import database
from aria.position_calculator import position_calculator


@pytest.fixture
def personal_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "instrument-tests.sqlite3")
    database.initialize_database("personal")


def _spec(**overrides):
    values = {
        "symbol": "mes",
        "name": "Micro E-mini S&P 500",
        "quote_currency": "usd",
        "contract_multiplier": 5,
        "tick_size": 0.25,
        "initial_margin": 1500,
        "initial_margin_currency": "usd",
        "commission_round_turn_quote": 1.24,
        "slippage_ticks": 1,
        "max_margin_fraction": 0.5,
        "exchange": "CME",
    }
    values.update(overrides)
    return values


def test_save_normalizes_and_get_ignores_case(personal_database):
    saved = instruments.save_futures_instrument(**_spec())

    assert saved["symbol"] == "MES"
    assert saved["quote_currency"] == "USD"
    assert saved["instrument_type"] == "futures"
    assert instruments.get_instrument("mes") == saved


def test_saving_again_replaces_values_without_a_duplicate(personal_database):
    instruments.save_futures_instrument(**_spec())
    updated = instruments.save_futures_instrument(**_spec(initial_margin=2000))

    assert updated["initial_margin"] == 2000
    assert [row["symbol"] for row in instruments.list_instruments()] == ["MES"]


def test_list_is_ordered_by_symbol(personal_database):
    instruments.save_futures_instrument(**_spec(symbol="ZZZ"))
    instruments.save_futures_instrument(**_spec(symbol="AAA"))

    assert [row["symbol"] for row in instruments.list_instruments()] == ["AAA", "ZZZ"]


def test_missing_instrument_is_reported(personal_database):
    with pytest.raises(instruments.InstrumentNotFoundError, match="NOPE"):
        instruments.get_instrument("NOPE")


def test_saved_row_works_with_the_calculator(personal_database):
    # Risk/contract = (20 + 1) ticks * 1.25 + 1.24 = 27.49; floor(100 / 27.49) = 3.
    row = instruments.save_futures_instrument(**_spec())
    account = {"account_size": 10_000, "risk_fraction": 0.01, "account_currency": "USD"}
    trade = {"entry": 5000, "stop": 4995, "target": 5010, "quote_to_account_rate": 1}

    data, _ = position_calculator(account, row, trade)

    assert data["contracts"] == 3


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"symbol": "../evil"}, "symbol"),
        ({"symbol": ""}, "symbol"),
        ({"name": " "}, "name"),
        ({"quote_currency": "EURO"}, "quote_currency"),
        ({"contract_multiplier": 0}, "contract_multiplier"),
        ({"tick_size": float("nan")}, "tick_size"),
        ({"initial_margin": -1}, "initial_margin"),
        ({"initial_margin_currency": "POUND"}, "initial_margin_currency"),
        ({"commission_round_turn_quote": -1}, "commission"),
        ({"slippage_ticks": 1.5}, "slippage_ticks"),
        ({"max_margin_fraction": 1.5}, "max_margin_fraction"),
    ],
)
def test_invalid_values_are_rejected_and_nothing_is_saved(
    personal_database, overrides, message
):
    with pytest.raises(ValueError, match=message):
        instruments.save_futures_instrument(**_spec(**overrides))

    assert instruments.list_instruments() == []
