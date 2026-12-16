"""Saved chats: one file each, closed chats kept, bad files reported."""

import json

import pytest

from aria import chats


def test_chat_survives_saving_and_loading():
    chat = chats.create_chat("  DAX   futures ")
    chat.transcript.append({"kind": "user", "text": "hi £5 [bold]"})
    chat.history.append({"role": "user", "content": "hi"})
    chat.stated = {"numbers": [1.5]}
    chat.is_open = False
    chats.save_chat(chat)

    loaded, problems = chats.load_chats()

    assert loaded == [chat]
    assert loaded[0].title == "DAX futures"
    assert problems == []


def test_chats_made_in_the_same_second_keep_their_order():
    titles = [f"Chat {number}" for number in range(20)]
    for title in titles:
        chats.create_chat(title)

    assert [chat.title for chat in chats.load_chats()[0]] == titles


@pytest.mark.parametrize("title", ["", "   ", "x" * 41])
def test_bad_names_are_refused(title):
    with pytest.raises(ValueError):
        chats.create_chat(title)


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", "{}", '{"chat_id": "other", "title": "DAX"}',
     '{"chat_id": "bad", "title": "DAX", "transcript": [{"kind": "user"}]}'],
)
def test_unreadable_chat_is_reported_and_left_alone(content):
    good = chats.create_chat("DAX")
    bad = chats.CHATS_DIR / "bad.json"
    bad.write_text(content)

    loaded, problems = chats.load_chats()

    assert loaded == [good]
    assert len(problems) == 1 and problems[0].startswith("bad.json")
    assert bad.read_text() == content


def test_chats_are_not_mistaken_for_journals():
    chat = chats.create_chat()
    path = chats.CHATS_DIR / f"{chat.chat_id}.json"
    assert json.loads(path.read_text())["title"] == "General"
    assert chats.DATA_DIR / "chats" != chats.DATA_DIR
