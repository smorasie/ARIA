"""Saved chats, one JSON file each in ``data/user/chats/``.

A closed chat is only hidden from the open list; nothing is deleted.
"""

import json
import os
import re
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from aria.paths import DATA_DIR

CHATS_DIR = DATA_DIR / "chats"
DEFAULT_TITLE = "General"
MAX_TITLE_LENGTH = 40


@dataclass
class Chat:
    chat_id: str
    title: str
    is_open: bool = True
    # The account this chat works on, by its key. Chats from before accounts have none.
    account_id: str | None = None
    last_used_at: str = ""
    # What the user sees: {"kind", "text"}.
    transcript: list[dict] = field(default_factory=list)
    # What the model sees, without the system prompt.
    history: list[dict] = field(default_factory=list)
    # The figures the user has stated, so the checks still work after a restart.
    stated: dict = field(default_factory=dict)


def clean_title(text: str) -> str:
    title = " ".join(text.split())
    if not title:
        raise ValueError("Please enter a name for the chat.")
    if len(title) > MAX_TITLE_LENGTH:
        raise ValueError(f"Chat names can be up to {MAX_TITLE_LENGTH} characters.")
    return title


def save_chat(chat: Chat) -> None:
    """Save an existing chat. A deleted chat is never written back, such as after a reset."""
    if not (Path(CHATS_DIR) / f"{chat.chat_id}.json").exists():
        raise FileNotFoundError("the chat was deleted")
    _write_chat(chat)


def _write_chat(chat: Chat) -> None:
    """Write the chat in one step, so a crash cannot leave a half-written file."""
    folder = Path(CHATS_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{chat.chat_id}.json"
    temporary_path = folder / f".{chat.chat_id}.tmp"
    temporary_path.write_text(
        json.dumps(asdict(chat), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary_path, path)


def touch(chat: Chat) -> None:
    chat.last_used_at = datetime.now(timezone.utc).isoformat()


def create_chat(title: str = DEFAULT_TITLE, account_id: str | None = None) -> Chat:
    now = datetime.now(timezone.utc)
    # Microseconds keep chats in the order they were created.
    chat = Chat(f"{now:%y%m%d-%H%M%S-%f}-{secrets.token_hex(2)}", clean_title(title))
    chat.account_id = account_id
    touch(chat)
    _write_chat(chat)
    return chat


def _read_chat(path: Path) -> Chat:
    chat = Chat(**json.loads(path.read_text(encoding="utf-8")))
    if chat.chat_id != path.stem or not re.fullmatch(r"[\w-]+", chat.chat_id):
        raise ValueError("the chat does not match its file name")
    if not all(isinstance(entry["text"], str) and entry["kind"] for entry in chat.transcript):
        raise ValueError("a message is incomplete")
    if not all(isinstance(message["role"], str) for message in chat.history):
        raise ValueError("the history is incomplete")
    if not isinstance(chat.account_id, str | None):
        raise ValueError("the account is not valid")
    chat.title = clean_title(chat.title)
    return chat


def load_chats() -> tuple[list[Chat], list[str]]:
    """Return every chat, oldest first, and a note about any file that can't be read."""
    chats, problems = [], []
    for path in sorted(Path(CHATS_DIR).glob("*.json")):
        try:
            chats.append(_read_chat(path))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            problems.append(f"{path.name}: {error}")
    return chats, problems
