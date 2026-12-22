"""Chat tests using a scripted model. All trade values are synthetic.

These prove that Python checks the model's requests. A real model is never used here.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from aria import account_repository as accounts
from aria import agents, assistant, cli
from aria import exchange_rates as rates
from aria import instrument_repository as instruments
from aria import journal as journals
from aria.local import database
from aria.tools import ToolRunner


class ScriptedModel:
    """Return prepared replies in order, recording what it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []
        self.formats = []

    def chat(self, messages, tools, response_format=None):
        self.seen.append(json.loads(json.dumps(messages)))
        self.formats.append(response_format)
        return self.replies.pop(0)


def _call(name, /, **arguments):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def _extracted(**fields):
    """A forced-JSON reply from the model."""
    return {"content": json.dumps(fields)}


def _say(text):
    return {"content": text}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db" / "aria.sqlite3")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path / "journals")
    database.initialize_database("personal")
    return tmp_path / "journals"


@pytest.fixture
def answers(monkeypatch):
    """Scripted answers for questions Python asks directly; none by default."""

    def install(*values):
        pending = list(values)

        def fake_input(prompt=""):
            if not pending:
                raise AssertionError(f"Unexpected question: {prompt}")
            return pending.pop(0)

        monkeypatch.setattr("builtins.input", fake_input)

    install()
    return install


@pytest.fixture
def ready(workspace):
    accounts.create_account(
        account_size=10_000, risk_fraction=0.01, leverage=1, account_currency="GBP",
        kind="paper", max_margin_fraction=0.5,
    )
    instruments.save_futures_instrument(
        symbol="TEST",
        name="Synthetic Index Future",
        quote_currency="EUR",
        contract_multiplier=1,
        tick_size=1,
        initial_margin=500,
        initial_margin_currency="GBP",
        commission_round_turn_quote=2,
        slippage_ticks=2,
    )
    return workspace


PLAN_TEXT = "How many TEST contracts for a short at 20000, stop 20020, target 19950?"
PLAN_ARGS = {"symbol": "TEST", "entry": 20000, "stop": 20020, "target": 19950}


def _results(model):
    """Return the tool results the model was given on its last turn."""
    return [
        json.loads(message["content"])
        for message in model.seen[-1]
        if message["role"] == "tool"
    ]


def test_request_inside_sentences_actually_runs_and_is_not_shown(workspace, answers, capsys):
    model = ScriptedModel(
        {"content": 'Sure.\n```json\n{"name": "get_status", "arguments": {}}\n```\nOne moment.'},
        _say("You have no account yet."),
    )

    reply = assistant.Conversation(model).send("How am I set up?")

    assert reply == "You have no account yet."
    assert _results(model)[0]["account"] is None


@pytest.mark.parametrize(
    "claim",
    [
        "Your new account size is 7500 GBP.",
        "Done, I've updated that for you.",
        "I've noted your balance.",
        "All saved!",
        "Your account size is now £7500.",
    ],
)
def test_false_claim_of_saving_is_corrected_by_python(ready, claim):
    # Real replies from qwen2.5-coder:7b claimed this without saving anything.
    model = ScriptedModel(_say(claim))

    reply = assistant.Conversation(model).send("funds are around 7500 these days")

    assert reply.startswith(claim)
    assert reply.endswith(assistant.NOT_SAVED_NOTE)
    assert accounts.retrieve_active_account()["account_size"] == 10_000


@pytest.mark.parametrize(
    "statement",
    [
        # The real reply that was wrongly corrected.
        "Your account is LIVE · TWR. You have one instrument saved: Micro-DAX Futures (FDX). "
        "No exchange rates have been set, and there are no trades waiting to be closed.",
        "Saved instruments: FDX.",
        "The exit reason was not recorded.",
        "No exchange rates have been saved.",
        "Nothing has been saved.",
        "You have 6 closed trades recorded.",
        "Your balance was last updated today.",
        "Would you like it saved?",
        "Is that saved anywhere?",
    ],
)
def test_saying_what_is_saved_is_not_a_claim_of_saving(ready, statement):
    reply = assistant.Conversation(ScriptedModel(_say(statement))).send("what have I got?")

    assert reply == statement


@pytest.mark.parametrize(
    "claim",
    [
        "Got it, saved.",
        "Don't worry, it's saved.",
        "No problem, I’ve updated that.",
        "I saved your trade.",
        "Your trade has been recorded.",
        "FDX has been saved.",
        "Your risk is now 2%.",
        "The balance is updated. Anything else?",
        "**Saved!**",
        "Successfully logged.",
        "I have changed your margin cap.",
    ],
)
def test_claims_of_saving_are_still_caught(claim):
    assert assistant.claims_a_save(claim)


def test_true_claim_of_saving_gets_no_correction(ready, answers):
    answers("y")
    model = ScriptedModel(
        _call("setup_account", account_size=7500), _say("Updated your balance.")
    )

    reply = assistant.Conversation(model).send("funds are around 7500 these days")

    assert reply == "Updated your balance."
    assert accounts.retrieve_active_account()["account_size"] == 7500


def test_failed_tool_followed_by_a_claim_is_corrected(ready):
    # The tool refused an amount the user never said, so nothing changed.
    model = ScriptedModel(_call("setup_account", account_size=9999), _say("Updated!"))

    reply = assistant.Conversation(model).send("I withdrew some")

    assert reply.endswith(assistant.NOT_SAVED_NOTE)


def test_ordinary_reply_gets_no_correction(ready):
    model = ScriptedModel(_say("Sorry to hear that. Take a break."))

    assert assistant.Conversation(model).send("rough morning") == "Sorry to hear that. Take a break."


def test_plain_conversation_uses_no_tools(workspace):
    model = ScriptedModel(_say("Hello! How can I help?"))

    reply = assistant.Conversation(model).send("Hi ARIA")

    assert reply == "Hello! How can I help?"
    assert not list(workspace.parent.glob("journals/*"))


def test_plan_asks_python_for_rate_prints_real_figures_and_creates_journal(
    ready, answers, capsys
):
    answers("0.8", "y")  # the rate and the confirmation, both asked by Python
    model = ScriptedModel(_call("plan_trade", **PLAN_ARGS), _say("Done."))

    reply = assistant.Conversation(model).send(PLAN_TEXT)

    assert "The decision is yours" in reply
    assert "should" not in reply.lower()
    assert len(model.seen) == 1  # the model does not comment on the result
    assert "Position size: 5 contract(s)" in capsys.readouterr().out
    journal = json.loads(next(ready.glob("*.json")).read_text(encoding="utf-8"))
    assert journal["plan"]["risk"]["planned_position_size"] == 5
    assert journal["calculation"]["quote_to_account_rate"] == 0.8


def test_invented_price_is_refused_and_nothing_is_created(ready, answers):
    model = ScriptedModel(
        _call("plan_trade", symbol="TEST", entry=20000, stop=20020, target=19999),
        _say("What is your target?"),
    )

    reply = assistant.Conversation(model).send("Size TEST, entry 20000, stop 20020")

    assert reply == "What is your target?"
    assert "has not said target" in _results(model)[0]["error"]
    assert not ready.exists() or not list(ready.iterdir())
    assert rates.get_rate("EUR", "GBP") is None


def test_new_plan_cannot_reuse_the_saved_plans_stop_and_target(ready, answers):
    # qwen3:8b did this on every run when asked for "a short at 20000" with no stop.
    answers("0.8", "y")
    model = ScriptedModel(
        _call("plan_trade", **PLAN_ARGS),
        _call("plan_trade", **PLAN_ARGS),
        _say("What stop and target?"),
    )
    conversation = assistant.Conversation(model)
    conversation.send(PLAN_TEXT)

    reply = conversation.send("size me a short on TEST at 20000 please")

    assert reply == "What stop and target?"
    assert "earlier trade" in _results(model)[-1]["error"]
    assert len(list(ready.glob("*.json"))) == 1


def test_new_plan_works_when_the_prices_are_stated_again(ready, answers):
    answers("0.8", "y")
    model = ScriptedModel(
        _call("plan_trade", **PLAN_ARGS),
        _call("plan_trade", what_if=True, **PLAN_ARGS),
    )
    conversation = assistant.Conversation(model)
    conversation.send(PLAN_TEXT)

    conversation.send(PLAN_TEXT)

    assert "contracts" in conversation.messages[-2]["content"]


def test_what_if_prices_can_still_be_saved_afterwards(ready, answers):
    answers("0.8", "y")
    model = ScriptedModel(
        _call("plan_trade", what_if=True, **PLAN_ARGS),
        _call("plan_trade", **PLAN_ARGS),
    )
    conversation = assistant.Conversation(model)
    conversation.send(PLAN_TEXT)

    conversation.send("ok, journal that one")

    assert len(list(ready.glob("*.json"))) == 1


def test_closed_trade_prices_cannot_start_a_new_plan(ready, answers):
    _planned(ready, answers)
    runner = ToolRunner()
    runner.record_user_message(CLOSE_TEXT)
    answers("", "", "", "", "y", "n")  # four review questions skipped
    closed = json.loads(
        runner.run("close_trade", {**CLOSE_ARGS, "notes": ["Waited for confirmation"]})
    )
    assert closed["outcome"]

    refused = runner.run(
        "plan_trade", {"symbol": "TEST", "entry": 20004, "stop": 20010, "target": 19960}
    )

    assert "earlier trade" in refused


def test_declining_the_journal_creates_no_file(ready, answers):
    answers("0.8", "n")
    model = ScriptedModel(_call("plan_trade", **PLAN_ARGS), _say("No problem."))

    reply = assistant.Conversation(model).send(PLAN_TEXT)

    assert reply == "OK, I didn't create a journal."

    assert not ready.exists() or not list(ready.iterdir())


def test_what_if_only_calculates(ready, answers, capsys):
    answers("0.8")
    model = ScriptedModel(_call("plan_trade", what_if=True, **PLAN_ARGS), _say("OK."))

    reply = assistant.Conversation(model).send(PLAN_TEXT)

    assert reply == "That's the calculation. Nothing was saved."
    assert "Position size: 5" in capsys.readouterr().out
    assert not ready.exists() or not list(ready.iterdir())


def test_model_cannot_supply_a_rate_it_invented(ready, answers):
    model = ScriptedModel(_call("set_exchange_rate", currency="EUR", rate=0.5), _say("?"))

    assistant.Conversation(model).send("What about the euro today?")

    assert "has not said rate" in _results(model)[0]["error"]
    assert rates.get_rate("EUR", "GBP") is None


def test_stated_rate_is_saved_and_then_not_asked_for(ready, answers, capsys):
    answers("y")
    model = ScriptedModel(
        _call("set_exchange_rate", currency="EUR", rate=0.8),
        _say("Saved."),
        _call("plan_trade", **PLAN_ARGS),
        _say("Done."),
    )
    conversation = assistant.Conversation(model)

    conversation.send("The euro is 0.8 today")
    conversation.send(PLAN_TEXT)

    assert "Using 1 EUR = 0.8 GBP" in capsys.readouterr().out


def _planned(ready, answers):
    answers("0.8", "y")
    conversation = assistant.Conversation(
        ScriptedModel(_call("plan_trade", **PLAN_ARGS), _say("Done."))
    )
    conversation.send(PLAN_TEXT)
    return next(ready.glob("*.json"))


CLOSE_TEXT = """Closed it. Opened at 20004 at 09:10, out at 19960 at 09:40, 5 contracts.
- Waited for confirmation
- Took profit early"""
CLOSE_ARGS = {
    "opening_price": 20004,
    "closing_price": 19960,
    "contracts": 5,
    "opening_time": "09:10",
    "closing_time": "09:40",
}


def test_close_keeps_the_users_words_and_python_does_the_pnl(ready, answers, capsys):
    path = _planned(ready, answers)
    # followed the plan, mistakes, feelings, lesson, confirm, keep the balance;
    # the saved rate is fresh, so no rate question
    answers("n", "Chased the entry", "", "Nervous", "", "Wait for the retest", "", "y", "n")
    # The model tries to reword the notes; Python uses the user's own bullets instead.
    model = ScriptedModel(
        _extracted(notes=["I displayed admirable patience."], **CLOSE_ARGS),
        _say("All saved."),
    )

    reply = assistant.Conversation(model).send(CLOSE_TEXT)

    assert reply == "That's in your journal now."
    assert len(model.seen) == 1  # only the forced extraction reached the model
    assert model.formats[0]["required"][0] == "opening_price"  # JSON was forced
    assert "Trade closed: win | net 168.00 GBP (calculated, estimate)" in capsys.readouterr().out
    journal = json.loads(path.read_text(encoding="utf-8"))
    assert journal["execution"]["status"] == "closed"
    assert journal["execution"]["opened_at"].endswith("T09:10Z")
    assert journal["execution"]["closed_at"].endswith("T09:40Z")
    assert journal["review"]["trader_notes"] == [
        "Waited for confirmation",
        "Took profit early",
    ]
    assert journal["review"]["followed_plan"] is False
    assert journal["review"]["mistakes"] == ["Chased the entry"]
    assert journal["review"]["emotional_state"] == ["Nervous"]
    assert journal["review"]["lesson"] == ["Wait for the retest"]


def _close_as_journal(path, trade_id, net_pnl):
    """Copy a planned journal into a closed trade with the given id and result."""
    journal = json.loads(path.read_text(encoding="utf-8"))
    journal["trade_id"] = trade_id
    journal["metadata"]["date"] = f"20{trade_id[:2]}-{trade_id[2:4]}-{trade_id[4:6]}"
    journal["execution"]["status"] = "closed"
    journal["result"]["net_pnl"] = net_pnl
    (path.parent / f"{trade_id}-test.json").write_text(json.dumps(journal), encoding="utf-8")


def test_list_trades_shows_closed_trades_newest_first(ready, answers, capsys):
    path = _planned(ready, answers)
    _close_as_journal(path, "261101-0900", -20.5)
    _close_as_journal(path, "261102-0900", 30.0)
    capsys.readouterr()
    runner = ToolRunner()

    result = json.loads(runner.run("list_trades", {"count": 1}))
    status = json.loads(runner.run("get_status", {}))

    assert result["closed_trades"] == 2
    assert [row["trade_id"] for row in result["trades"]] == ["261102-0900"]
    assert result["trades"][0]["net_pnl"] == 30.0
    assert "261102-0900  TEST  short  +30.00 GBP" in capsys.readouterr().out
    assert status["closed_trades"] == 2
    assert len(status["trades_waiting_to_close"]) == 1  # the plan is still open


def test_listed_trades_get_a_fixed_reply(ready, answers):
    path = _planned(ready, answers)
    _close_as_journal(path, "261101-0900", 5.0)
    model = ScriptedModel(_call("list_trades"), _say("You made a fortune!"))

    reply = assistant.Conversation(model).send("Tell me about my latest trades")

    assert reply.startswith("Those are from your journals: 1 closed trades in all.")


def test_list_trades_ignores_a_made_up_count(ready, answers):
    path = _planned(ready, answers)
    _close_as_journal(path, "261101-0900", 5.0)

    result = json.loads(ToolRunner().run("list_trades", {"count": "lots"}))

    assert result["closed_trades"] == 1


def test_notes_rewritten_by_the_model_are_refused(ready, answers):
    # The check on the tool itself, for when the model requests it directly.
    path = _planned(ready, answers)
    original = path.read_bytes()
    runner = ToolRunner()
    runner.record_user_message(CLOSE_TEXT)

    result = runner.run(
        "close_trade", {"notes": ["I displayed admirable patience."], **CLOSE_ARGS}
    )

    assert "own words" in json.loads(result)["error"]
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"closing_price": 19000}, "closing_price"),
        ({"contracts": 7}, "contracts"),
        ({"closing_time": "12:00"}, "closing_time"),
    ],
)
def test_invented_closing_details_are_refused(ready, answers, change, message):
    path = _planned(ready, answers)
    original = path.read_bytes()
    model = ScriptedModel(_extracted(**{**CLOSE_ARGS, **change}), _say("Sorry."))

    assistant.Conversation(model).send(CLOSE_TEXT)

    assert message in _results(model)[0]["error"]
    assert path.read_bytes() == original


def test_declining_a_close_leaves_the_journal_unchanged(ready, answers):
    path = _planned(ready, answers)
    original = path.read_bytes()
    answers("", "", "", "", "n")
    model = ScriptedModel(_extracted(**CLOSE_ARGS), _say("OK."))

    assistant.Conversation(model).send(CLOSE_TEXT)

    assert path.read_bytes() == original


def test_negative_platform_pnl_keeps_its_sign(ready, answers):
    path = _planned(ready, answers)
    answers("", "", "", "", "y", "n")  # four review questions skipped
    model = ScriptedModel(_extracted(realised_pnl=42.5, **CLOSE_ARGS), _say("OK."))

    assistant.Conversation(model).send(f"{CLOSE_TEXT}\nPlatform says -42.5")

    assert json.loads(path.read_text(encoding="utf-8"))["result"]["net_pnl"] == -42.5


def test_unusable_forced_reply_falls_back_to_normal_chat(ready, answers):
    path = _planned(ready, answers)
    original = path.read_bytes()
    model = ScriptedModel({"content": "not json"}, _say("What were your prices?"))

    reply = assistant.Conversation(model).send("Closed it at 09:40")

    assert reply == "What were your prices?"
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "text",
    [
        "should I go long again now?",
        "Should I close this trade?",
        "do you think I should buy here",
        "would it be a good entry?",
    ],
)
def test_decision_questions_are_answered_by_python_not_the_model(workspace, text):
    model = ScriptedModel()  # any model call would fail: it has no replies

    reply = assistant.Conversation(model).send(text)

    assert reply == assistant.DECISION_REPLY
    assert model.seen == []


@pytest.mark.parametrize(
    "text",
    [
        "how many contracts should I use for this plan?",
        "what is my risk per trade?",
        "I had a good morning",
    ],
)
def test_ordinary_questions_still_reach_the_model(workspace, text):
    model = ScriptedModel(_say("Sure."))

    assert assistant.Conversation(model).send(text) == "Sure."


def test_bullet_notes_are_exact():
    text = "Closed it.\n- First point\n* Second point\n  • Third, indented\nnot a bullet"

    assert assistant.bullet_notes(text) == ["First point", "Second point", "Third, indented"]


def test_setup_and_instrument_need_stated_values_and_confirmation(workspace, answers):
    answers("y", "paper", "", "y")
    model = ScriptedModel(
        _call("setup_account", account_size=8000, risk_percent=2, home_currency="GBP"),
        _say("Saved."),
        _call(
            "save_instrument",
            symbol="abc",
            name="Example",
            quote_currency="EUR",
            contract_multiplier=1,
            tick_size=1,
            margin=400,
        ),
        _say("Saved."),
    )
    conversation = assistant.Conversation(model)

    conversation.send("My account is 8000 GBP and I risk 2 percent")
    conversation.send("Add ABC, priced in EUR, multiplier 1, tick 1, margin 400")

    assert accounts.retrieve_active_account()["risk_fraction"] == 0.02
    saved = instruments.get_instrument("ABC")
    assert (saved["initial_margin"], saved["initial_margin_currency"]) == (400, "GBP")


def test_new_account_needs_all_details(workspace, answers):
    model = ScriptedModel(_call("setup_account", account_size=8000), _say("?"))

    assistant.Conversation(model).send("My account is 8000")

    assert "needs its size" in _results(model)[0]["error"]
    assert accounts.retrieve_active_account() is None


def test_unknown_instrument_lists_what_is_saved(ready, answers):
    model = ScriptedModel(_call("plan_trade", **{**PLAN_ARGS, "symbol": "DAX"}), _say("?"))

    reply = assistant.Conversation(model).send(PLAN_TEXT.replace("TEST", "DAX"))

    assert "For DAX I still need" in reply
    assert "Already saved: TEST" in reply


def test_unknown_tool_and_bad_arguments_are_reported(workspace, answers):
    runner = ToolRunner()

    assert "Unknown tool" in runner.run("place_order", {"symbol": "TEST"})
    assert "Bad request" in runner.run("plan_trade", {"nonsense": 1})


def test_no_order_placing_tool_exists():
    names = {schema["function"]["name"] for schema in assistant.TOOL_SCHEMAS}

    assert names == {
        "get_status",
        "plan_trade",
        "close_trade",
        "list_trades",
        "get_journal",
        "mark_not_taken",
        "show_performance",
        "set_exchange_rate",
        "setup_account",
        "save_instrument",
    }


def test_tool_loop_stops_if_the_model_never_finishes(workspace, answers):
    model = ScriptedModel(*[_call("get_status") for _ in range(assistant.MAX_TOOL_ROUNDS)])

    reply = assistant.Conversation(model).send("Status?")

    assert "stuck" in reply


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ({"content": "Just words about plan_trade."}, []),
        ({"content": '{"name": "place_order", "arguments": {}}'}, []),
        ({"content": '{"some": "json"}'}, []),
        ({"content": "{not json"}, []),
        ({"content": None}, []),
        (
            {"content": '{"name": "get_status", "arguments": {}}'},
            [{"name": "get_status", "arguments": {}}],
        ),
        (
            {"content": '```json\n{"name": "get_status", "arguments": {}}\n```'},
            [{"name": "get_status", "arguments": {}}],
        ),
        # A real reply from qwen2.5-coder:7b: sentences around a code block.
        (
            {
                "content": "Let's calculate that.\n\n```json\n"
                '{"name": "get_status", "arguments": {}}\n```\n\nThis will check.'
            },
            [{"name": "get_status", "arguments": {}}],
        ),
        (
            {"content": 'Here: {"name": "place_order", "arguments": {"symbol": "X"}}'},
            [],
        ),
        (
            {"content": "", "tool_calls": [{"function": {"name": "get_status"}}]},
            [{"name": "get_status", "arguments": {}}],
        ),
    ],
)
def test_extract_tool_calls(message, expected):
    assert assistant.extract_tool_calls(message) == expected


@pytest.fixture
def fake_ollama():
    """A local HTTP server standing in for Ollama."""
    state = {"status": 200, "body": {"message": {"content": "Hello"}}, "request": None}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            state["request"] = json.loads(self.rfile.read(length))
            body = state["body"]
            streaming = isinstance(body, list)
            payload = (
                "\n".join(json.dumps(chunk) for chunk in body) + "\n"
                if streaming else json.dumps(body)
            ).encode("utf-8")
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/x-ndjson" if streaming else "application/json")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


def test_client_sends_model_and_tools_and_reads_reply(fake_ollama):
    client = assistant.OllamaClient("some-model", fake_ollama["url"])

    reply = client.chat([{"role": "user", "content": "Hi"}], assistant.TOOL_SCHEMAS)

    assert reply == {"content": "Hello"}
    assert fake_ollama["request"]["model"] == "some-model"
    assert fake_ollama["request"]["stream"] is False
    assert fake_ollama["request"]["think"] is False
    assert fake_ollama["request"]["tools"] == assistant.TOOL_SCHEMAS
    assert "format" not in fake_ollama["request"]


def test_client_sends_forced_format(fake_ollama):
    schema = {"type": "object"}

    assistant.OllamaClient("m", fake_ollama["url"]).chat([], [], response_format=schema)

    assert fake_ollama["request"]["format"] == schema


def test_client_streams_text_and_accumulates_tool_calls(fake_ollama):
    call = {"function": {"name": "get_status", "arguments": {}}}
    fake_ollama["body"] = [
        {"message": {"content": "Checking "}, "done": False},
        {"message": {"content": "now", "tool_calls": [call]}, "done": False},
        {"message": {"content": ""}, "done": True},
    ]
    tokens = []
    client = assistant.OllamaClient("m", fake_ollama["url"])

    reply = client.stream_chat([], assistant.TOOL_SCHEMAS, on_token=lambda: tokens.append(True))

    assert fake_ollama["request"]["stream"] is True
    assert tokens == [True, True]
    assert reply == {"role": "assistant", "content": "Checking now", "tool_calls": [call]}


def test_client_reports_missing_model(fake_ollama):
    fake_ollama["status"] = 404
    fake_ollama["body"] = {"error": "model not found"}

    with pytest.raises(assistant.OllamaError, match="model not found"):
        assistant.OllamaClient("nope", fake_ollama["url"]).chat([], [])


def test_client_reports_unreachable_service():
    with pytest.raises(assistant.OllamaError, match="Is it running"):
        assistant.OllamaClient("m", "http://127.0.0.1:9").chat([], [])


def test_bare_aria_starts_chat_and_reports_ollama_being_down(
    ready, monkeypatch, capsys
):
    monkeypatch.setattr(
        assistant.OllamaClient,
        "__init__",
        lambda self, model=None, url=None: (
            setattr(self, "model", model),
            setattr(self, "url", "http://127.0.0.1:9"),
        )[0],
    )
    pending = ["Hello"]
    monkeypatch.setattr("builtins.input", lambda _prompt="": pending.pop(0))

    assert cli.main([]) == 1

    assert "Is it running" in capsys.readouterr().err


def test_chat_exits_cleanly(ready, monkeypatch, capsys):
    pending = ["", "exit"]
    monkeypatch.setattr("builtins.input", lambda _prompt="": pending.pop(0))

    assert cli.main(["chat", "--model", "some-model"]) == 0

    assert "some-model" in capsys.readouterr().out


def test_asking_in_chat_to_review_a_trade_sends_it_to_the_named_agent(ready, answers, monkeypatch):
    path = _planned(ready, answers)
    _close_as_journal(path, "261101-0900", -20.5)
    monkeypatch.setattr(agents, "installed", lambda: ["claude"])
    agents.connect("claude", "Coach")
    sent = []
    monkeypatch.setattr(agents, "review", lambda key, journal: sent.append((key, journal["trade_id"])) or "Fine.")
    model = ScriptedModel()

    reply = assistant.Conversation(model).send("ask coach to review my last trade")

    assert reply == "That's the review."
    assert sent == [("claude", "261101-0900")]
    assert model.seen == []  # the model was never involved


def test_review_in_chat_without_an_agent_explains_how_to_connect(ready, answers):
    path = _planned(ready, answers)
    _close_as_journal(path, "261101-0900", -20.5)

    reply = assistant.Conversation(ScriptedModel()).send("review my last trade")

    assert "aria agents connect" in reply


def test_a_message_to_an_agent_in_chat_goes_to_that_agent_and_not_the_model(ready, monkeypatch):
    monkeypatch.setattr(agents, "installed", lambda: ["claude"])
    agents.connect("claude", "Coach")
    asked = []
    monkeypatch.setattr(agents, "ask", lambda key, question: asked.append((key, question)) or "Wait for the retest.")
    model = ScriptedModel()

    reply = assistant.Conversation(model).send("ask Coach why I keep chasing entries")

    assert reply == "Coach: Wait for the retest."
    assert asked == [("claude", "why I keep chasing entries")]
    assert model.seen == []
