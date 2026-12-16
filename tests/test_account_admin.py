"""Archive, restore and reset. All data is synthetic and in temporary folders."""

import asyncio
import json
from datetime import datetime, timezone

import pytest
from textual.widgets import Input, OptionList, SelectionList

from aria import account_admin, account_scope, analysis, assistant, chats, cli, journal_scan
from aria import account_repository as accounts
from aria import journal as journals
from aria.local import database
from aria.position_calculator import futures_entry
from aria.tools import TOOL_SCHEMAS, ToolRunner
from aria.tui.app import AriaApp, Composer
from aria.tui.dialogs import ChoiceDialog, ConfirmResetDialog, SelectDialog, SetupDialog


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Two accounts with a journal and a chat each, a loose journal and a backup."""
    folder = tmp_path / "user"
    folder.mkdir()
    monkeypatch.setattr(database, "DB_PATH", folder / "aria.db")
    monkeypatch.setattr(journals, "JOURNAL_DIR", folder)
    monkeypatch.setattr(chats, "CHATS_DIR", folder / "chats")
    database.initialize_database("personal")
    data, _ = futures_entry(
        {"account_size": 10_000, "risk_fraction": 0.01, "account_currency": "GBP"},
        entry=20_000, stop=20_020, target=19_950, contract_multiplier=1, tick_size=1,
        quote_currency="EUR", quote_to_account_rate=0.8, initial_margin_quote=500,
        instrument="TEST",
    )
    made = {"folder": folder, "data": data}
    for minute, (name, kind, label) in enumerate((("twr", "live", "TWR"), ("main", "paper", "Main"))):
        account = accounts.create_account(
            account_size=5000, start_balance=5000, risk_fraction=0.01, leverage=1,
            account_currency="GBP", user_name="Sam", kind=kind, label=label,
            max_margin_fraction=0.5,
        )
        made[name] = account
        now = datetime(2026, 2, 10, 9, minute, tzinfo=timezone.utc)
        made[f"{name}_file"] = journals.create_journal(data, now=now, account=account)
        made[f"{name}_chat"] = chats.create_chat(f"{label} chat", account["account_key"])
    loose = datetime(2026, 2, 10, 9, 5, tzinfo=timezone.utc)
    made["loose_file"] = journals.create_journal(data, now=loose)
    (folder / "backups" / "one").mkdir(parents=True)
    (folder / "backups" / "one" / "copy.json").write_text("{}")
    (folder / "my-own-folder").mkdir()
    (folder / "my-own-folder" / "keep.txt").write_text("mine")
    return made


@pytest.fixture
def answers(monkeypatch):
    def install(*values):
        pending = list(values)

        def fake_input(prompt=""):
            if not pending:
                raise AssertionError(f"Unexpected question: {prompt}")
            return pending.pop(0)

        monkeypatch.setattr("builtins.input", fake_input)

    install()
    return install


def key(world, name="twr"):
    return world[name]["account_key"]


def files(folder):
    """Every file except the database, with its contents."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file() and path.name != "aria.db"
    }


def erase(world, keys, keep=True, drop_chats=False, drop_backups=False):
    plan = account_admin.plan_reset(keys)
    return account_admin.reset(
        plan, typed=plan.phrase, keep_journals=keep,
        delete_chats=drop_chats, delete_backups=drop_backups,
    )


# ------------------------------------------------------------------- archive


def test_archive_hides_the_account_and_keeps_its_data(world):
    original = world["twr_file"].read_bytes()

    closed = account_admin.archive([key(world)])

    assert [a["label"] for a in accounts.list_accounts()] == ["Main"]
    assert [a["label"] for a in accounts.archived_accounts()] == ["TWR"]
    assert world["twr_file"].read_bytes() == original
    assert closed == [world["twr_chat"].chat_id]
    assert [c.is_open for c in chats.load_chats()[0]] == [False, True]
    # Its journals still have an owner, so the loading screen doesn't ask about them.
    assert journal_scan.scan().unassigned == 1
    assert analysis.load_journal_data().unassigned(accounts.known_keys()) == 1
    assert "Archived, not counted: LIVE · TWR" in account_scope.accounts_summary()


@pytest.mark.parametrize(
    "use",
    [
        lambda k: accounts.update_account(account_size=1, account_key=k),
        lambda k: accounts.confirm_account(k),
        lambda k: accounts.validate_account(k),
        lambda k: journal_scan.assign(journal_scan.scan().groups[0].items, k),
    ],
)
def test_an_archived_account_is_read_only(world, use):
    account_admin.archive([key(world)])

    with pytest.raises(accounts.AccountArchivedError):
        use(key(world))


@pytest.mark.parametrize("tool", ["mark_not_taken", "get_status", "list_trades"])
def test_chat_tools_refuse_an_archived_account(world, tool):
    account_admin.archive([key(world)])

    assert "archived" in ToolRunner(key(world)).run(tool, {})


@pytest.mark.parametrize("command", ["close", "skip", "delete"])
def test_commands_cannot_change_an_archived_journal(world, answers, command):
    trade_id = journals.read_journal(world["twr_file"])["trade_id"]
    original = world["twr_file"].read_bytes()
    account_admin.archive([key(world)])

    assert cli.main([command, trade_id]) == 1
    assert world["twr_file"].read_bytes() == original


def test_archiving_while_a_save_waits_stops_the_save(world, monkeypatch):
    original = world["twr_file"].read_bytes()

    def archive_then_say_yes(_prompt=""):
        account_admin.archive([key(world)])
        return "y"

    monkeypatch.setattr("builtins.input", archive_then_say_yes)

    assert "archived" in ToolRunner(key(world)).run("mark_not_taken", {})
    assert world["twr_file"].read_bytes() == original


def test_restore_brings_back_everything(world):
    account_admin.archive([key(world), key(world, "main")])

    account_admin.restore([key(world), key(world, "main")])

    assert len(accounts.list_accounts()) == 2
    assert accounts.validate_account(key(world))["start_balance"] == 5000


def test_archiving_several_is_all_or_none(world):
    with pytest.raises(LookupError):
        account_admin.archive([key(world), "acct-gone"])

    assert len(accounts.list_accounts()) == 2


def test_an_archived_name_cannot_be_reused(world):
    account_admin.archive([key(world)])

    with pytest.raises(accounts.AccountAlreadyExistsError, match="restore it"):
        accounts.create_account(
            account_size=1, risk_fraction=0.01, leverage=1, account_currency="GBP",
            kind="live", label="TWR", max_margin_fraction=0.5,
        )


# --------------------------------------------------------------------- reset


def test_planning_and_previewing_change_nothing(world):
    before = files(world["folder"])

    plan = account_admin.plan_reset([key(world)])
    text = account_admin.preview(plan, False, True, True)

    assert files(world["folder"]) == before and len(accounts.list_accounts()) == 2
    assert "Accounts erased: 1" in text
    assert "Journals DELETED: 1" in text
    assert "Chats DELETED: 1" in text
    assert "Backup files DELETED: 1" in text
    assert "my-own-folder/" in text


@pytest.mark.parametrize("keep", [True, False])
@pytest.mark.parametrize("drop_chats", [True, False])
@pytest.mark.parametrize("drop_backups", [True, False])
def test_reset_does_exactly_what_was_chosen(world, keep, drop_chats, drop_backups):
    folder = world["folder"]
    before = files(folder)
    owned = world["twr_file"].name
    chat = f"chats/{world['twr_chat'].chat_id}.json"

    result = erase(world, [key(world)], keep, drop_chats, drop_backups)

    expected = dict(before)
    journal = expected.pop(owned)
    if keep:
        expected[f"archive/{result.archive_folder.name}/live-twr/{owned}"] = journal
    if drop_chats:
        del expected[chat]
    else:
        closed = json.loads(expected[chat]) | {"is_open": False}
        assert json.loads((folder / chat).read_text()) == closed
        expected[chat] = (folder / chat).read_bytes()
    if drop_backups:
        del expected["backups/one/copy.json"]
    assert files(folder) == expected
    assert [a["label"] for a in accounts.list_accounts()] == ["Main"]


def test_kept_journals_are_not_asked_about_at_startup(world):
    erase(world, [key(world)])

    assert journal_scan.scan().unassigned == 1  # only the one that was already loose


def test_an_archived_account_can_be_reset(world):
    account_admin.archive([key(world)])

    erase(world, [key(world)])

    assert accounts.archived_accounts() == []


def test_reset_everything_takes_loose_journals_too_and_leaves_other_folders(world):
    folder = world["folder"]

    erase(world, None, keep=False, drop_chats=True, drop_backups=True)

    assert files(folder) == {"my-own-folder/keep.txt": b"mine"}
    assert accounts.known_keys() == set()
    assert accounts.saved_user_name() is None


@pytest.mark.parametrize("typed", ["", "yes", "twr", "live-tw", "reset all"])
def test_the_name_must_be_typed(world, typed):
    before = files(world["folder"])
    plan = account_admin.plan_reset([key(world)])

    with pytest.raises(ValueError):
        account_admin.reset(
            plan, typed=typed, keep_journals=False, delete_chats=True, delete_backups=True
        )

    assert files(world["folder"]) == before and len(accounts.list_accounts()) == 2


@pytest.mark.parametrize("change", ["journal", "chat", "backup", "account"])
def test_anything_changed_after_the_preview_stops_the_reset(world, change):
    plan = account_admin.plan_reset([key(world)])
    if change == "journal":
        world["twr_file"].write_text(world["twr_file"].read_text() + "\n")
    elif change == "chat":
        chats.create_chat("Another", key(world))
    elif change == "backup":
        (world["folder"] / "backups" / "one" / "new.json").write_text("{}")
    else:
        accounts.update_account(account_size=1, account_key=key(world))
    before = files(world["folder"])

    with pytest.raises(RuntimeError, match="nothing was erased"):
        account_admin.reset(
            plan, typed=plan.phrase, keep_journals=False, delete_chats=True, delete_backups=True
        )

    assert files(world["folder"]) == before and len(accounts.list_accounts()) == 2


def test_a_failure_part_way_keeps_the_account_so_it_can_be_run_again(world, monkeypatch):
    plan = account_admin.plan_reset([key(world)])

    def full_disk(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(account_admin.os, "rename", full_disk)

    with pytest.raises(RuntimeError, match="still there"):
        account_admin.reset(
            plan, typed=plan.phrase, keep_journals=True, delete_chats=False, delete_backups=False
        )

    assert len(accounts.list_accounts()) == 2


def test_a_link_for_backups_is_never_followed(world, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious").write_text("x")
    backups = world["folder"] / "backups"
    (backups / "one" / "link").symlink_to(outside)

    erase(world, [key(world)], drop_backups=True)

    assert (outside / "precious").exists() and not backups.exists()


def test_a_backup_folder_that_is_a_link_is_left_alone(world, tmp_path):
    backups = world["folder"] / "backups"
    outside = tmp_path / "outside-backups"
    backups.rename(outside)
    backups.symlink_to(outside)

    erase(world, [key(world)], drop_backups=True)

    assert (outside / "one" / "copy.json").exists()


def test_a_chat_that_shows_the_account_is_included(world):
    moved = world["main_chat"]
    moved.transcript.append({"kind": "data", "text": "LIVE · TWR: latest 6 trades"})
    chats.save_chat(moved)

    assert len(account_admin.plan_reset([key(world)]).chat_files) == 2


def test_a_deleted_chat_is_never_written_back(world):
    erase(world, [key(world)], drop_chats=True)

    with pytest.raises(FileNotFoundError):
        chats.save_chat(world["twr_chat"])


def test_erased_balances_are_not_left_in_the_database_file(world):
    accounts.update_account(user_name="Zebedee-Unique", account_key=key(world))

    erase(world, None)

    assert b"Zebedee-Unique" not in (world["folder"] / "aria.db").read_bytes()


# ------------------------------------------------------- never from the model


def test_no_tool_can_archive_or_reset():
    names = " ".join(schema["function"]["name"] for schema in TOOL_SCHEMAS)

    assert not any(word in names for word in ("archive", "reset", "erase", "remove", "restore"))


@pytest.mark.parametrize(
    "text",
    [
        "/reset", "/archive", "/reset live-twr", "can we remove an account?",
        "delete my live-twr account", "please archive the paper account",
    ],
)
def test_chat_explains_and_changes_nothing(world, text):
    before = files(world["folder"])

    class NoModel:
        def chat(self, *args, **kwargs):
            raise AssertionError("The model should not be used here.")

    reply = assistant.Conversation(NoModel(), ToolRunner(key(world, "main"))).send(text)

    assert reply == assistant.ADMIN_REPLY
    assert files(world["folder"]) == before and len(accounts.list_accounts()) == 2


@pytest.mark.parametrize(
    "text",
    ["delete journal 260210-0900", "my account is 5000 now", "remove that trade from my account"],
)
def test_other_requests_are_not_account_removal(text):
    assert not account_scope.is_admin_request(text)


# -------------------------------------------------------------- command line


def test_archive_command_defaults_to_no(world, answers):
    answers("")

    assert cli.main(["account", "archive", "live-twr"]) == 0
    assert len(accounts.list_accounts()) == 2


def test_archive_and_restore_commands(world, answers):
    answers("y")

    assert cli.main(["account", "archive", "live-twr"]) == 0
    assert len(accounts.list_accounts()) == 1
    assert cli.main(["account", "restore", "live-twr"]) == 0
    assert len(accounts.list_accounts()) == 2


@pytest.mark.parametrize(("typed", "left"), [("", 2), ("wrong", 2), ("live-twr", 1)])
def test_reset_command_needs_the_name(world, answers, typed, left):
    answers("1", "1", "1", typed)

    assert cli.main(["account", "reset", "live-twr"]) == 0
    assert len(accounts.list_accounts()) == left


@pytest.mark.parametrize("extra", [[], ["live-twr", "--all"]])
def test_reset_command_needs_names_or_all(world, answers, extra):
    assert cli.main(["account", "reset", *extra]) == 1
    assert len(accounts.list_accounts()) == 2


# ------------------------------------------------------------------------ app


class Offline:
    model = "none"

    def problem(self):
        return None

    def chat(self, *args, **kwargs):
        raise AssertionError("The model should not be used here.")


def drive(script, size=(140, 44)):
    app = AriaApp(client=Offline(), loading_seconds=0)

    async def run():
        async with app.run_test(size=size) as pilot:

            async def until(condition):
                for _ in range(400):
                    await pilot.pause(0.02)
                    if condition():
                        return
                raise AssertionError(f"Timed out on {app.screen}")

            async def screen(kind, title=""):
                await until(
                    lambda: isinstance(app.screen, kind)
                    and app.focused is not None
                    and title in app.screen.title_text
                )

            # One journal has no account, so startup asks about it first.
            await screen(ChoiceDialog)
            await pilot.press("escape")
            await until(lambda: not app.starting and len(app.screen_stack) == 1)
            await script(app, pilot, until, screen)

    asyncio.run(run())


async def typed_command(app, pilot, command):
    app.query_one(Composer).load_text(command)
    await pilot.press("enter")


async def choose(app, pilot, option):
    choices = app.screen.query_one("#choices", OptionList)
    choices.highlighted = choices.get_option_index(option)
    await pilot.press("enter")


async def select(app, pilot, value):
    app.screen.query_one("#choices", SelectionList).select(value)
    await pilot.pause()
    await pilot.press("enter")


def test_archive_and_restore_in_the_app(world):
    async def script(app, pilot, until, screen):
        await typed_command(app, pilot, "/archive")
        await screen(SelectDialog, "Archive")
        await pilot.press("enter")  # nothing is selected to begin with
        await pilot.pause()
        assert isinstance(app.screen, SelectDialog)
        await select(app, pilot, key(world))
        await screen(ChoiceDialog, "Archive")
        await choose(app, pilot, "yes")
        await until(lambda: world["twr_chat"].chat_id in app.closed)
        assert world["twr_chat"].chat_id not in app.sessions

        await typed_command(app, pilot, "/restore")
        await screen(SelectDialog, "Restore")
        await select(app, pilot, key(world))
        await until(lambda: len(accounts.list_accounts()) == 2)

    drive(script)


def test_enter_does_not_archive(world):
    async def script(app, pilot, until, screen):
        await typed_command(app, pilot, "/archive")
        await screen(SelectDialog, "Archive")
        await select(app, pilot, key(world))
        await screen(ChoiceDialog, "Archive")
        await pilot.press("enter")
        await until(lambda: len(app.screen_stack) == 1)

    drive(script)
    assert len(accounts.list_accounts()) == 2


def test_an_archived_chat_is_read_only(world):
    async def script(app, pilot, until, screen):
        chat = world["twr_chat"].chat_id
        await app._retire_chats(account_admin.archive([key(world)]), deleted=False)
        await app._open_chat(app.closed[chat])
        app.query_one(Composer).load_text("my account is 1 now")
        await pilot.press("enter")
        await pilot.pause()
        assert app.query_one(Composer).text == "my account is 1 now"
        assert not app.sessions[chat].busy and len(app.screen_stack) == 1
        assert app.sessions[chat].chat.account_id == key(world)

    drive(script)


@pytest.mark.parametrize("size", [(140, 44), (80, 24)])
def test_reset_in_the_app_asks_each_question_and_needs_the_name(world, size):
    async def script(app, pilot, until, screen):
        await typed_command(app, pilot, "/reset")
        await screen(SelectDialog, "Reset")
        await select(app, pilot, key(world))
        for part, answer in (("journals", "keep"), ("chats", "delete"), ("backups", "keep")):
            await screen(ChoiceDialog, part)
            assert app.screen.query_one("#choices", OptionList).highlighted is None
            await choose(app, pilot, answer)
        await screen(ConfirmResetDialog)
        await pilot.pause()
        field = app.screen.query_one("#phrase", Input)
        assert app.screen.region.contains_region(field.region) and field.region.height
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmResetDialog) and len(accounts.list_accounts()) == 2
        field.value = "live-twr"
        field.focus()
        await pilot.press("enter")
        await until(lambda: len(app.screen_stack) == 1 and len(accounts.list_accounts()) == 1)
        await until(lambda: world["twr_chat"].chat_id not in app.sessions)
        assert world["twr_chat"].chat_id not in app.closed

    drive(script, size)
    assert len(list((world["folder"] / "archive").rglob("*.json"))) == 1


@pytest.mark.parametrize("stop_at", ["journals", "confirm"])
def test_escape_at_any_point_erases_nothing(world, stop_at):
    before = files(world["folder"])

    async def script(app, pilot, until, screen):
        await typed_command(app, pilot, "/reset")
        await screen(SelectDialog, "Reset")
        await select(app, pilot, key(world))
        await screen(ChoiceDialog, "journals")
        if stop_at == "confirm":
            for part in ("journals", "chats", "backups"):
                await screen(ChoiceDialog, part)
                await choose(app, pilot, "delete")
            await screen(ConfirmResetDialog)
        await pilot.press("escape")
        await until(lambda: len(app.screen_stack) == 1)

    drive(script)
    after = files(world["folder"])
    assert {k: v for k, v in after.items() if not k.startswith("chats/")} == {
        k: v for k, v in before.items() if not k.startswith("chats/")
    }
    assert len(accounts.list_accounts()) == 2 and len(chats.load_chats()[0]) == 2


def test_resetting_everything_leads_back_to_first_setup(world):
    async def script(app, pilot, until, screen):
        await typed_command(app, pilot, "/reset")
        await screen(SelectDialog, "Reset")
        await select(app, pilot, "all")
        for part in ("journals", "chats", "backups"):
            await screen(ChoiceDialog, part)
            await choose(app, pilot, "delete")
        await screen(ConfirmResetDialog)
        field = app.screen.query_one("#phrase", Input)
        field.value = "reset all"
        field.focus()
        await pilot.press("enter")
        await screen(SetupDialog)

    drive(script)
    assert accounts.known_keys() == set()


# Bringing back what a reset kept


def test_journals_kept_by_a_reset_come_back(world):
    original, loose = world["twr_file"].read_bytes(), world["loose_file"].read_bytes()
    erase(world, [key(world)])
    [kept] = account_admin.returnable_journals()

    result = account_admin.bring_back([kept.ref])

    assert (result.moved, result.left) == (1, ())
    assert world["twr_file"].read_bytes() == original
    assert world["loose_file"].read_bytes() == loose
    assert not account_admin.kept_journals()
    [group] = result.to_assign  # the older loose journal isn't asked about again
    assert [item.path for item in group.items] == [world["twr_file"]]
    assert (group.kind, group.label) == ("live", "TWR")


def test_journals_that_had_no_account_are_not_asked_about(world):
    erase(world, None)

    result = account_admin.bring_back([kept.ref for kept in account_admin.kept_journals()])

    assert result.moved == 3 and world["loose_file"].exists()
    assert sorted(group.title for group in result.to_assign) == [
        "brought back from live-twr", "brought back from paper-main",
    ]


def test_a_journal_copied_back_by_hand_is_not_offered_again(world):
    original = world["twr_file"].read_bytes()
    erase(world, [key(world)])
    copy = json.loads(original)
    copy["metadata"]["account_id"] = key(world, "main")
    world["twr_file"].write_text(json.dumps(copy))

    [kept] = account_admin.kept_journals()

    assert (kept.ready, kept.already_back, kept.other_versions) == ((), 1, 0)
    assert not account_admin.returnable_journals()


def test_a_different_journal_with_that_id_is_never_replaced(world):
    original = world["twr_file"].read_bytes()
    erase(world, [key(world)])
    changed = json.loads(original)
    changed["plan"]["strategy"] = "edited since"
    world["twr_file"].write_text(json.dumps(changed))
    before = files(world["folder"])

    [kept] = account_admin.kept_journals()
    result = account_admin.bring_back([kept.ref])

    assert kept.other_versions == 1 and result.moved == 0
    assert files(world["folder"]) == before


def test_the_same_trade_kept_twice_comes_back_once(world):
    erase(world, [key(world)])
    [kept] = account_admin.kept_journals()
    older = world["folder"] / "archive" / "250101-000000-000000" / "live-twr"
    older.mkdir(parents=True)
    (older / world["twr_file"].name).write_bytes(kept.ready[0].read_bytes())

    result = account_admin.bring_back([item.ref for item in account_admin.kept_journals()])

    assert (result.moved, len(result.left)) == (1, 1)
    assert (older / world["twr_file"].name).exists()


def test_bring_back_ignores_a_folder_it_was_not_given(world):
    erase(world, [key(world)])
    before = files(world["folder"])

    assert account_admin.bring_back(["../../elsewhere"]).moved == 0
    assert files(world["folder"]) == before


def test_restore_journals_command_assigns_only_those(world, answers):
    erase(world, [key(world)])
    answers("1", "y", "1")  # the folder, yes, then give them to Main

    assert cli.main(["account", "restore-journals"]) == 0
    assert journals.account_id_of(journals.read_journal(world["twr_file"])) == key(world, "main")
    assert journals.account_id_of(journals.read_journal(world["loose_file"])) is None


@pytest.mark.parametrize("answer", ["", "n"])
def test_restore_journals_command_needs_a_yes(world, answers, answer):
    erase(world, [key(world)])
    answers("1", answer)

    assert cli.main(["account", "restore-journals"]) == 0
    assert not world["twr_file"].exists()


def test_chat_cannot_bring_journals_back():
    assert account_scope.is_admin_request("bring back my journals")
    assert not account_scope.is_admin_request("show my journals")


def test_restore_in_the_app_brings_journals_back(world):
    async def script(app, pilot, until, screen):
        erase(world, [key(world)])
        [kept] = account_admin.returnable_journals()
        await typed_command(app, pilot, "/restore")
        await screen(SelectDialog, "Restore")
        await select(app, pilot, kept.ref)
        await screen(ChoiceDialog, "Whose")
        await choose(app, pilot, key(world, "main"))
        await until(
            lambda: journals.account_id_of(journals.read_journal(world["twr_file"])) == key(world, "main")
        )
        assert journals.account_id_of(journals.read_journal(world["loose_file"])) is None

    drive(script)
