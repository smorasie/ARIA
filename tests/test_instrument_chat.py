"""Adding an instrument in chat: the conversation from a real report. All synthetic."""

import json

import pytest

from aria import account_repository as accounts
from aria import assistant, instrument_text
from aria import instrument_repository as instruments
from aria import journal as journals
from aria.local import database
from aria.tools import ToolRunner

PLAN_MESSAGE = "entry 6850 --stop 6843 --target 6864 --rate 1 --strategy Pullback"
PASTED_JSON = """"MES": {
  "exchange": "CME",
  "quote_currency": "USD",
  "multiplier": 5,
  "tick_size": 0.25,
  "tick_value": 1.25,
  "margin_initial": 2508.48,
  "margin_intraday": null
}"""


class OneCall:
    """A model that asks for one tool, as qwen3 did, and must not be needed again."""

    model = "fake"

    def __init__(self, name, arguments):
        self.calls = [{"function": {"name": name, "arguments": arguments}}]

    def chat(self, *args, **kwargs):
        assert self.calls, "The model should not be used here."
        calls, self.calls = self.calls, []
        return {"tool_calls": calls}


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "aria.db")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path)
    database.initialize_database("personal")
    account = accounts.create_account(
        account_size=10_000, risk_fraction=0.01, leverage=1, account_currency="USD",
        user_name="Sam", kind="live", label="US", max_margin_fraction=0.5,
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    plan = {"symbol": "MES", "entry": 6850, "stop": 6843, "target": 6864, "rate": 1}
    return assistant.Conversation(
        OneCall("plan_trade", plan), ToolRunner(account["account_key"])
    )


@pytest.mark.parametrize(
    "details",
    [
        PASTED_JSON,
        'MES : "quote_currency": "USD", "tick_size": 0.25, '
        '"contract_multiplier": $5 per index point, "margin_initial": 2508.48',
        "MES: quote currency: USD, tick size: 0.25, contract multiplier: $5, "
        "margin details: 2508.48",
    ],
)
def test_the_waiting_plan_is_sized_once_the_instrument_is_given(chat, details):
    first = chat.send(f"MES {PLAN_MESSAGE}")
    assert "For MES I still need" in first and "don't send it again" in first

    reply = chat.send(details)

    assert "saved as" in reply
    saved = instruments.get_instrument("MES")
    assert (saved["name"], saved["contract_multiplier"], saved["tick_size"]) == ("MES", 5, 0.25)
    assert saved["initial_margin"] == 2508.48
    journal = json.loads(journals.journal_paths()[0].read_text())
    assert journal["plan"]["strategy"] == "Pullback"


@pytest.mark.parametrize("invented", [{"symbol": "UNKNOWN"}, {"symbol": "ES"}, {}])
def test_a_symbol_the_user_never_typed_is_asked_for(chat, invented):
    chat.client = OneCall(
        "plan_trade", {"entry": 6850, "stop": 6843, "target": 6864, **invented}
    )
    assert "Which instrument" in chat.send(PLAN_MESSAGE)

    assert "For MES I still need" in chat.send("MES")
    assert "saved as" in chat.send(PASTED_JSON)
    assert len(journals.journal_paths()) == 1


def test_only_the_missing_details_are_asked_for(chat):
    chat.send(f"MES {PLAN_MESSAGE}")

    reply = chat.send("MES: priced in USD, multiplier 5")

    assert "the tick size and the margin per contract in USD" in reply
    assert "currency it is priced in" not in reply
    assert "the margin per contract" in chat.send("tick size 0.25")
    assert "saved as" in chat.send("2508.48")


def test_extra_and_alternative_arguments_are_accepted(chat):
    chat.runner.record_user_message("MES USD 5 0.25 2508.48 1.25")

    result = chat.runner.run(
        "save_instrument",
        {"symbol": "MES", "quote_currency": "USD", "multiplier": 5, "tick_size": 0.25,
         "margin_initial": 2508.48, "tick_value": 1.25},
    )

    assert json.loads(result) == {"saved": True}


@pytest.mark.parametrize(
    "text",
    ["my margin cap is 30", "what is the tick size 0.25?", "stop after 2 losses a day"],
)
def test_ordinary_messages_are_not_instrument_details(text):
    assert instrument_text.read(text) is None
