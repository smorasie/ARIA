"""The terminal app, driven by key presses with a scripted model and temporary data."""

import asyncio
import json
import threading

import pytest
from textual import events
from textual.widgets import Input, OptionList, Static

from aria import account_repository as accounts
from aria import analysis, chats, cli, console
from aria import instrument_repository as instruments
from aria import journal as journals
from aria.assistant import MAX_CONTEXT_MESSAGES, Conversation
from aria.local import database
from aria.tools import ToolRunner
from aria.tui import panels
from aria.tui.app import AriaApp, ChatLog, Composer
from aria.tui.dialogs import ChatNameDialog, ReminderDialog, SetupDialog
from aria.tui.loading import LoadingScreen
from aria.tui.theme import GREEN, RED

PLAN = {"symbol": "TEST", "entry": 20000, "stop": 20020, "target": 19950}
PLAN_TEXT = "Shorting TEST at 20000, stop 20020, target 19950. How many contracts?"
CLOSE_TEXT = """Closed it. In at 20004 at 09:10, out at 19960 at 09:40, 3 contracts.
- Waited for confirmation
- Took profit early"""


class Model:
    """Plans when asked about a short; otherwise replies in words."""

    model = "scripted"

    def __init__(self):
        self.seen = []
        self.gate = None
        self.offline = None

    def problem(self):
        return self.offline

    def chat(self, messages, tools, response_format=None):
        self.seen.append(json.loads(json.dumps(messages)))
        if self.gate:
            self.gate.wait(5)
        text = messages[-1]["content"]
        if response_format:
            return {"content": json.dumps({
                "opening_price": 20004, "closing_price": 19960, "contracts": 3,
                "opening_time": "09:10", "closing_time": "09:40"})}
        if text.startswith("Shorting"):
            return {"content": "", "tool_calls": [
                {"function": {"name": "plan_trade", "arguments": PLAN}}]}
        if text == "fail":
            raise RuntimeError("model broke")
        return {"content": f"Reply to [b]{text}[/b]"}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "aria.sqlite3")
    monkeypatch.setattr(journals, "JOURNAL_DIR", tmp_path / "journals")
    database.initialize_database("personal")
    return tmp_path


@pytest.fixture
def ready(workspace):
    accounts.create_account(account_size=8000, risk_fraction=0.01, leverage=1,
                            account_currency="GBP", user_name="Sam", kind="paper",
                            max_margin_fraction=0.5)
    instruments.save_futures_instrument(
        symbol="TEST", name="Test Future", quote_currency="EUR", contract_multiplier=1,
        tick_size=1, initial_margin=600, initial_margin_currency="GBP")
    return workspace


def drive(script, model=None, size=(140, 44)):
    """Run the app and pass the script a small helper."""
    app = AriaApp(client=model or Model(), loading_seconds=0)

    async def run():
        async with app.run_test(size=size) as pilot:
            for _ in range(200):
                await pilot.pause(0.01)
                if not isinstance(app.screen, LoadingScreen) and (
                    (len(app.screen_stack) > 1 and app.focused is not None)
                    or (len(app.screen_stack) == 1 and not app.starting)
                ):
                    break
            await pilot.pause()
            await script(app, Helper(app, pilot))

    asyncio.run(run())
    return app


class Helper:
    def __init__(self, app, pilot):
        self.app, self.pilot = app, pilot

    @property
    def session(self):
        return self.app.sessions[self.app.active_id]

    async def until(self, condition):
        for _ in range(200):
            await self.pilot.pause(0.02)
            if condition():
                return
        raise AssertionError("Timed out")

    async def press(self, *keys):
        await self.pilot.press(*keys)
        await self.pilot.pause()

    async def enter(self, text):
        self.app.screen_stack[0].query_one(Composer).load_text(text)
        await self.press("enter")

    async def say(self, text):
        session = self.session
        await self.enter(text)
        await self.until(lambda: not session.busy)

    async def question(self, part):
        await self.until(lambda: self.session.question and part in self.session.question.label)

    async def new_chat(self, name):
        await self.press("ctrl+n")
        await self.until(lambda: isinstance(self.app.focused, Input))
        self.app.screen.query_one(Input).value = name
        await self.press("enter")
        await self.until(lambda: self.session.chat.title == name)

    def shown(self):
        return [(entry["kind"], entry["text"]) for entry in self.session.chat.transcript]


def test_first_opening_asks_questions_in_a_pop_up(workspace):
    async def script(app, user):
        assert isinstance(app.screen, SetupDialog)
        await user.press("escape")
        await user.press("ctrl+n")
        assert isinstance(app.screen, SetupDialog)
        for field, value in (("name", "Sam"), ("kind", "paper"), ("currency", "pounds"), ("size", "-1"), ("risk", "1")):
            app.screen.query_one(f"#{field}", Input).value = value
        await user.pilot.click("#save")
        assert "three-letter" in str(app.screen.query_one("#currency-error", Static).render())
        assert "greater than zero" in str(app.screen.query_one("#size-error", Static).render())
        assert accounts.retrieve_active_account() is None
        await user.pilot.pause(0.3)  # Textual ignores a second click within 0.2 seconds
        app.screen.query_one("#currency", Input).value = "gbp"
        app.screen.query_one("#size", Input).value = "£8,000"
        await user.pilot.click("#save")
        await user.until(lambda: not isinstance(app.screen, SetupDialog))
        assert "8,000.00 GBP" in str(app.query_one("#account", Static).render())

    drive(script)
    account = accounts.retrieve_active_account()
    assert (account["user_name"], account["account_size"], account["risk_fraction"]) == ("Sam", 8000, 0.01)


@pytest.mark.parametrize("size", [(140, 44), (100, 30), (80, 24)])
def test_every_setup_field_and_button_fits(workspace, size):
    async def script(app, user):
        for selector in ("#name", "#kind", "#margin", "#currency", "#size", "#risk", "#save", "#cancel"):
            region = app.screen.query_one(selector).region
            assert region.height and app.screen.region.contains_region(region), selector

    drive(script, size=size)


def test_the_mascot_settles_even_if_its_timer_fires_early(ready, monkeypatch):
    async def script(app, user):
        await user.until(lambda: app.connection_checked)
        # The clock hasn't reached the end when the timer fires.
        monkeypatch.setattr("aria.tui.app.monotonic", lambda: 0.0)
        app._mascot_activity(app.active_id, "success")
        assert app.mascot.state == "success"
        await user.until(lambda: app.mascot.state == "idle")

    drive(script)


def test_quitting_setup_saves_nothing(workspace):
    async def script(app, user):
        await user.pilot.click("#cancel")

    drive(script)
    assert accounts.retrieve_active_account() is None


def test_second_opening_asks_nothing(ready):
    async def script(app, user):
        assert len(app.screen_stack) == 1
        assert isinstance(app.focused, Composer)

    drive(script)


def test_weekly_reminder_confirms_the_account_size(ready):
    with database.get_conn() as conn:
        conn.execute("UPDATE account_profiles SET last_confirmed_at = '2026-01-01T00:00:00+00:00'")

    async def script(app, user):
        assert isinstance(app.screen, ReminderDialog)
        assert app.screen.query_one("#size", Input).value == "8000"
        app.screen.query_one("#size", Input).value = "8500"
        await user.press("enter")

    drive(script)
    account = accounts.retrieve_active_account()
    assert account["account_size"] == 8500
    assert not account["last_confirmed_at"].startswith("2026-01-01")


def test_plan_and_close_a_trade_in_the_app(ready):
    async def script(app, user):
        await user.enter(PLAN_TEXT)
        await user.question("How many GBP is 1 EUR")
        await user.enter("0.85")
        await user.question("Create the journal")
        assert not journals.journal_paths()
        await user.enter("")
        await user.until(lambda: not user.session.busy)
        assert "TEST short" in str(app.query_one("#plans", Static).render())

        await user.enter(CLOSE_TEXT)
        await user.question("Did you follow the plan")
        await user.enter("y")
        await user.question("Any mistakes")
        await user.enter("Moved my stop")
        await user.question("How were you feeling")
        await user.enter("Calm")
        await user.question("lesson from this trade")
        await user.enter("Be patient")
        await user.question("Save this to the journal")
        await user.enter("y")
        await user.question("Update PAPER · Main balance 8,000.00 → 8,112.20 GBP")
        await user.enter("y")
        await user.until(lambda: not user.session.busy)
        assert app.mascot.state == "success"
        assert "+112.20 GBP" in str(app.query_one("#performance", Static).render())
        assert "8,112.20 GBP" in str(app.query_one("#account", Static).render())
        text = "\n".join(text for _, text in user.shown())
        assert "Position size: 4 contract(s)" in text
        assert "Create the journal for this plan in PAPER · Main? [Y/n] yes" in text
        await user.until(lambda: app.mascot.state == "idle")

    drive(script)
    journal = json.loads(journals.journal_paths()[0].read_text())
    assert journal["execution"]["status"] == "closed"
    assert journal["review"]["trader_notes"] == ["Waited for confirmation", "Took profit early"]
    assert journal["review"]["followed_plan"] is True
    assert journal["review"]["mistakes"] == ["Moved my stop"]
    assert journal["review"]["emotional_state"] == ["Calm"]
    assert journal["review"]["lesson"] == ["Be patient"]


def test_notes_question_takes_several_lines(ready):
    async def script(app, user):
        await user.enter(PLAN_TEXT)
        await user.question("How many GBP")
        await user.enter("0.85")
        await user.question("Create the journal")
        await user.enter("")
        await user.until(lambda: not user.session.busy)
        await user.enter(CLOSE_TEXT.splitlines()[0])
        await user.question("Final thoughts")
        await user.enter("- first\n\n- second")
        for question in ("follow the plan", "Any mistakes", "How were you feeling", "lesson from"):
            await user.question(question)
            await user.enter("")
        await user.question("Save this")
        await user.enter("")
        await user.question("Update PAPER")
        await user.enter("n")
        await user.until(lambda: not user.session.busy)

    drive(script)
    assert json.loads(journals.journal_paths()[0].read_text())["review"]["trader_notes"] == ["first", "second"]


def test_open_journal_deletion_requires_explicit_confirmation(ready):
    model = Model()

    async def script(app, user):
        await user.enter(PLAN_TEXT)
        await user.question("How many GBP")
        await user.enter("0.85")
        await user.question("Create the journal")
        await user.enter("yes")
        await user.until(lambda: not user.session.busy)
        path, = journals.journal_paths()
        trade_id = json.loads(path.read_text())["trade_id"]
        command = f"Please delete open journal {trade_id}"

        await user.enter(command)
        await user.question(f"Permanently delete journal {trade_id} (TEST short) from PAPER · Main?")
        await user.enter("")
        await user.until(lambda: not user.session.busy)
        assert path.exists()
        assert user.shown()[-1] == ("aria", "Deletion cancelled.")

        await user.enter(command)
        await user.question("Permanently delete")
        await user.enter("yes")
        await user.until(lambda: not user.session.busy)
        assert not path.exists()
        assert user.shown()[-1] == ("aria", f"Journal {trade_id} deleted.")
        assert "None waiting." in str(app.query_one("#plans", Static).render())
        assert len(model.seen) == 1

    drive(script, model=model)


def test_escape_cancels_a_question_and_saves_nothing(ready):
    async def script(app, user):
        await user.enter(PLAN_TEXT)
        await user.question("How many GBP")
        await user.enter("0.85")
        await user.question("Create the journal")
        await user.press("escape")
        await user.until(lambda: not user.session.busy)
        assert user.shown()[-1][1].startswith("Cancelled")
        assert user.session.conversation.messages[1:] == []
        await user.say("hello")
        assert user.shown()[-1] == ("aria", "Reply to [b]hello[/b]")

    drive(script)
    assert not journals.journal_paths()


def test_model_and_tool_errors_are_shown_and_the_chat_still_works(ready, monkeypatch):
    def unavailable_report(*args, **kwargs):
        raise OSError("report unavailable")

    monkeypatch.setattr(analysis, "build_report", unavailable_report)

    async def script(app, user):
        await user.say("fail")
        assert user.shown()[-1] == ("notice", "That didn't work: model broke")
        assert app.mascot.state == "error"
        await user.say("hello")
        assert user.shown()[-1][0] == "aria"
        assert app.mascot.state == "idle"
        await user.say("show my performance")
        assert user.shown()[-1] == ("aria", "I couldn't do that: report unavailable")
        assert app.mascot.state == "error"

    drive(script)


def test_separate_chats_open_close_and_reopen(ready):
    model = Model()

    async def script(app, user):
        await user.new_chat("DAX")
        await user.say("about dax")
        await user.new_chat("USDGBP")
        await user.say("about cable")
        assert [s.chat.title for s in app.sessions.values()] == ["General", "DAX", "USDGBP"]
        # Each chat only knows its own messages and subject.
        assert "about dax" not in json.dumps(model.seen[-1])
        assert '"USDGBP"' in model.seen[-1][0]["content"]

        await user.press("ctrl+up")
        assert user.session.chat.title == "DAX"
        dax = app.active_id
        await user.press("ctrl+w")
        assert dax not in app.sessions and dax in app.closed
        assert len(app.query(ChatLog)) == 2

        chat_list = app.query_one(OptionList)
        chat_list.focus()
        chat_list.highlighted = chat_list.get_option_index(dax)
        await user.press("enter")
        await user.until(lambda: app.active_id == dax)
        await user.say("still there?")
        assert "about dax" in json.dumps(model.seen[-1])

    drive(script, model)


def test_chats_come_back_after_a_restart(ready):
    model = Model()

    async def first(app, user):
        await user.new_chat("DAX")
        await user.say("remember 20000")
        await user.new_chat("Revision")
        await user.press("ctrl+w")

    async def second(app, user):
        assert [s.chat.title for s in app.sessions.values()] == ["General", "DAX"]
        assert [chat.title for chat in app.closed.values()] == ["Revision"]
        # Only the active chat is on screen; both were drawn at once before.
        assert [log.session for log in app.query(ChatLog) if log.display] == [user.session]
        while user.session.chat.title != "DAX":
            await user.press("ctrl+down")
        assert user.shown()[0] == ("user", "remember 20000")
        assert 20000 in user.session.conversation.runner.stated()["numbers"]
        await user.say("and now?")
        assert "remember 20000" in json.dumps(model.seen[-1])

    drive(first, model)
    drive(second, model)


def test_closing_every_chat_and_starting_again(ready):
    async def script(app, user):
        await user.press("ctrl+w")
        assert app.active_id is None
        await user.press("ctrl+w")
        assert app.query_one(Composer).disabled
        await user.new_chat("DAX")
        assert not app.query_one(Composer).disabled

    drive(script)


def test_rename_changes_the_subject_and_escape_keeps_it(ready):
    async def script(app, user):
        await user.press("f2")
        app.screen.query_one(Input).value = "Gold"
        await user.press("enter")
        await user.until(lambda: user.session.chat.title == "Gold")
        assert user.session.conversation.topic == "Gold"
        await user.press("f2")
        assert isinstance(app.screen, ChatNameDialog)
        await user.press("escape")
        assert user.session.chat.title == "Gold"

    drive(script)
    assert chats.load_chats()[0][0].title == "Gold"


def test_busy_chat_stays_open_while_another_is_used(ready):
    model = Model()
    model.gate = threading.Event()

    async def script(app, user):
        first = user.session
        await user.enter("slow one")
        await user.press("ctrl+w")
        assert first.chat.chat_id in app.sessions
        await user.enter("too soon")
        assert app.query_one(Composer).text == "too soon"
        await user.new_chat("DAX")
        model.gate.set()
        await user.until(lambda: not first.busy)
        assert first.chat.transcript[-1]["text"] == "Reply to [b]slow one[/b]"
        assert user.shown() == []
        await user.press("ctrl+up")
        assert app.query_one(Composer).text == "too soon"

    drive(script, model)


def test_typing_enter_sends_and_ctrl_j_adds_a_line(ready):
    async def script(app, user):
        await user.press("h", "i", "ctrl+j", "y", "o", "u")
        assert app.query_one(Composer).text == "hi\nyou"
        await user.press("enter")
        await user.until(lambda: len(user.shown()) == 2)
        assert user.shown()[0] == ("user", "hi\nyou")
        assert app.query_one(Composer).text == ""

    drive(script)


def test_missing_ollama_is_shown(ready):
    model = Model()
    model.offline = "Ollama is not running"

    async def script(app, user):
        await user.until(lambda: "OLLAMA IS NOT RUNNING" in str(app.query_one("#state", Static).render()))

    drive(script, model)


@pytest.mark.parametrize(
    ("size", "visible"),
    [
        ((140, 44), {"braille-mascot", "left", "right"}),
        ((140, 32), {"braille-mascot", "left", "right"}),
        ((80, 24), {"braille-mascot", "right"}),
        ((80, 20), {"right"}),
    ],
)
def test_logo_is_top_right_and_layout_fits(ready, size, visible):
    async def script(app, user):
        ids = ("braille-mascot", "left", "right")
        assert {i for i in ids if app.query_one(f"#{i}").region.height} == visible
        assert not app.query("#wordmark")
        chat_list = app.query_one("#chat-list").region
        assert chat_list.x > size[0] / 2 and chat_list.right <= size[0]
        if app.mascot.region.height:
            assert app.mascot.region.x > size[0] / 2
            assert app.mascot.region.right <= size[0] and app.mascot.region.bottom <= chat_list.y
            assert app.mascot.content_size == ((28, 14) if size[1] >= 30 else (24, 12))
        assert app.query_one(Composer).region.bottom < size[1]
        await user.press("ctrl+b")
        assert bool(app.query_one("#left").region.height) is ("left" not in visible)
        assert app.mascot.region.height == 0 and app.mascot._timer is None

    drive(script, size=size)


def test_compact_layout_cycles_views_and_keeps_the_draft(ready):
    async def script(app, user):
        composer = app.query_one(Composer)
        chat_list = app.query_one(OptionList)
        overview = app.query_one("#left")

        assert composer.region.width >= 46
        assert app.query_one("#state").region.height == 1
        composer.load_text("working draft")
        await user.press("ctrl+b")
        assert chat_list.region.width >= 46
        assert app.focused is chat_list
        assert not composer.region.height

        await user.press("ctrl+b")
        assert overview.region.width == 48
        assert app.focused is overview
        assert not chat_list.region.height

        await user.press("ctrl+b")
        assert not overview.region.height
        assert app.focused is composer
        assert composer.text == "working draft"

        await user.press("ctrl+b", "enter")
        assert app.focused is composer
        assert composer.text == "working draft"

    drive(script, size=(48, 18))


def test_mascot_thinks_pulses_on_tokens_and_rests_while_waiting(ready):
    begin_stream = threading.Event()
    finish_stream = threading.Event()

    class StreamingModel(Model):
        def stream_chat(self, messages, tools, *, on_token, response_format=None):
            begin_stream.wait(5)
            on_token()
            finish_stream.wait(5)
            return self.chat(messages, tools, response_format=response_format)

    async def script(app, user):
        mascot = app.mascot
        assert mascot.state == "idle"
        try:
            await user.enter(PLAN_TEXT)
            assert user.session.busy and mascot.state == "thinking"
            begin_stream.set()
            await user.until(lambda: mascot.state == "working")
            assert mascot._last_token is not None
        finally:
            begin_stream.set()
            finish_stream.set()

        await user.question("How many GBP")
        assert mascot.state == "idle"
        await user.press("escape")
        await user.until(lambda: not user.session.busy)
        app.post_message(events.AppBlur())
        await user.until(lambda: mascot._timer is None)
        app.post_message(events.AppFocus())
        await user.until(lambda: mascot._timer is not None)

    drive(script, StreamingModel(), size=(80, 24))


def test_profit_is_green_loss_is_red_and_values_are_not_coloured_by_the_heading():
    text = panels.message_text("data", "Net result: +5.00 GBP\nAverage loss: -3.00 GBP")
    styles = {text.plain[s.start:s.end]: str(s.style) for s in text.spans}
    assert styles == {"+5.00": GREEN, "-3.00": RED}
    assert str(panels.account_panel(None).style) == ""


def test_overview_matches_the_report():
    day = analysis.date(2026, 3, 2)
    trades = [analysis.Trade(f"26030{n}-0900", "s", "T", "paper", currency, day, None, pnl, None)
              for n, (currency, pnl) in enumerate([("GBP", 10.0), ("GBP", -4.0), ("EUR", 99.0)])]
    view = analysis.overview(analysis.JournalData(trades, [], []), "GBP")
    assert (view.summary.total, view.recent, view.other_currencies) == (6.0, [10.0, -4.0], 1)


def test_long_chats_send_recent_messages_starting_with_the_user():
    history = [{"role": role, "content": str(n)} for n in range(40) for role in ("user", "assistant")]
    context = Conversation.__new__(Conversation)
    context.messages = [{"role": "system", "content": "rules"}, *history, {"role": "user", "content": "new"}]

    sent = context._context()

    assert sent[0]["role"] == "system" and sent[1]["role"] == "user"
    assert sent[-1]["content"] == "new"
    assert MAX_CONTEXT_MESSAGES <= len(sent) - 1 <= MAX_CONTEXT_MESSAGES + 1


def test_restored_chat_keeps_the_earlier_trade_guard():
    runner = ToolRunner()
    runner.record_user_message("short at 20000 at 09:10")
    runner._plan_numbers.clear()
    restored = ToolRunner()
    restored.restore_stated(json.loads(json.dumps(runner.stated())))
    with pytest.raises(ValueError, match="earlier trade"):
        restored._stated_plan_price("entry", 20000)


def test_console_change_only_affects_its_own_block(capsys):
    class Quiet(console.Console):
        def show(self, text):
            pass

    with console.use(Quiet()):
        console.show("hidden")
    console.show("shown")
    assert capsys.readouterr().out == "shown\n"


def test_aria_opens_the_app_in_a_terminal_and_plain_chat_on_request(workspace, monkeypatch):
    from aria.tui import app as app_module

    opened = []
    monkeypatch.setattr(app_module, "run_app", lambda model: opened.append(model) or 0)
    monkeypatch.setattr(cli, "_in_terminal", lambda: True)
    assert cli.main([]) == 0
    assert cli.main(["chat", "--model", "other"]) == 0
    assert opened == [None, "other"]

    monkeypatch.setattr("builtins.input", lambda _="": (_ for _ in ()).throw(EOFError))
    assert cli.main(["chat", "--plain"]) == 1
    assert opened == [None, "other"]


def test_start_offers_to_connect_an_installed_agent_and_asks_for_its_name(ready, monkeypatch):
    from aria import agents
    from aria.tui.dialogs import AgentNameDialog, ChoiceDialog

    monkeypatch.setattr(agents, "installed", lambda: ["claude"])
    checked = []
    monkeypatch.setattr(agents, "check_connection", lambda key: checked.append(key) or "OK")

    async def script(app, user):
        pass

    app = AriaApp(client=Model(), loading_seconds=0)

    async def run():
        async with app.run_test(size=(140, 44)) as pilot:
            for expected in (ChoiceDialog, AgentNameDialog):
                for _ in range(200):
                    await pilot.pause(0.02)
                    if isinstance(app.screen, expected):
                        break
                assert isinstance(app.screen, expected)
                if expected is ChoiceDialog:
                    assert "Claude Code" in app.screen.title_text
                    await pilot.press("up", "enter")  # "Yes"
                else:
                    assert app.screen.query_one("#name").value == "Claude"
                    app.screen.query_one("#name").value = "Coach"
                    await pilot.click("#save")
            for _ in range(100):
                await pilot.pause(0.02)
                if checked:
                    break

    asyncio.run(run())
    assert agents.connected() == {"claude": "Coach"}
    assert checked == ["claude"]


def test_declining_the_offer_is_remembered(ready, monkeypatch):
    from aria import agents
    from aria.tui.dialogs import ChoiceDialog

    monkeypatch.setattr(agents, "installed", lambda: ["codex"])
    app = AriaApp(client=Model(), loading_seconds=0)

    async def run():
        async with app.run_test(size=(140, 44)) as pilot:
            for _ in range(200):
                await pilot.pause(0.02)
                if isinstance(app.screen, ChoiceDialog):
                    break
            await pilot.press("enter")  # the highlighted answer is "No"
            await pilot.pause(0.3)

    asyncio.run(run())
    assert agents.to_offer() == [] and agents.connected() == {}
