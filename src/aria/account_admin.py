"""Archive, restore and reset (erase) accounts.

Only the F3 menu, typed app commands and ``aria account`` call this module. No chat tool
does, so the model can never archive or erase anything.
"""

import json
import os
import re
import shutil
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from aria import account_repository as accounts
from aria import chats, journal_scan
from aria import journal as journals
from aria import rules

RESET_ALL_PHRASE = "reset all"
_STAMP = re.compile(r"\d{6}-\d{6}-\d{6}")


@dataclass(frozen=True)
class FileMark:
    """A file as it was when the user saw the preview."""

    path: Path
    size: int
    changed: int


def _mark(path: Path) -> FileMark:
    details = path.lstat()
    return FileMark(path, details.st_size, details.st_mtime_ns)


def _names(selected) -> str:
    return ", ".join(accounts.display_name(account) for account in selected)


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def archive_question(selected: list[dict]) -> str:
    keys = {account["account_key"] for account in selected}
    owned = Counter()
    for path in journals.journal_paths():
        try:
            journal = journals.read_journal(path)
        except (OSError, ValueError):
            continue
        if journals.account_id_of(journal) in keys:
            owned[str(journal["execution"].get("status"))] += 1
    lines = [
        f"Archive {_names(selected)}?",
        f"{_count(sum(owned.values()), 'journal')} kept, out of totals. Its chats are closed "
        "and kept. Read-only until restored.",
    ]
    if live := owned[journals.STATUS_LIVE]:
        lines.append(f"{_count(live, 'live position')} can't be closed until it is restored.")
    if plans := owned[journals.STATUS_PLANNED]:
        lines.append(f"{_count(plans, 'open plan')} can't be closed until it is restored.")
    return "\n".join(lines)


def archive(keys: list[str]) -> list[str]:
    """Archive accounts, close their chats and return those chats' IDs."""
    accounts.set_archived(keys, True)
    closed = []
    for chat in chats.load_chats()[0]:
        if chat.account_id in keys:
            chat.is_open = False
            chats.save_chat(chat)
            closed.append(chat.chat_id)
    return closed


def restore(keys: list[str]) -> None:
    accounts.set_archived(keys, False)


@dataclass(frozen=True)
class ResetPlan:
    """Exactly what a reset will touch, worked out before the user confirms."""

    selected: tuple[dict, ...]
    everything: bool
    journals: tuple[tuple[str, FileMark], ...]  # (the account's short name, file)
    chat_files: tuple[FileMark, ...]
    chat_titles: tuple[str, ...]
    backup_files: tuple[FileMark, ...]
    untouched: tuple[str, ...]
    rule_ids: tuple[int, ...]

    @property
    def phrase(self) -> str:
        """What the user types to confirm."""
        if self.everything:
            return RESET_ALL_PHRASE
        return " ".join(accounts.slug(account) for account in self.selected)

    def confirms(self, typed: str) -> bool:
        return " ".join(typed.split()).casefold() == self.phrase.casefold()


def _backup_folder() -> Path:
    return Path(journals.JOURNAL_DIR) / "backups"


def plan_reset(keys: list[str] | None) -> ResetPlan:
    """Work out a reset without changing anything. ``None`` means every account."""
    existing = accounts.list_accounts() + accounts.archived_accounts()
    everything = keys is None
    selected = existing if everything else [a for a in existing if a["account_key"] in keys]
    if not everything and (not keys or len(selected) != len(set(keys))):
        raise accounts.AccountNotFoundError("Choose accounts that exist.")
    by_key = {account["account_key"]: account for account in selected}

    owned = []
    for path in journals.journal_paths():
        try:
            key = journals.account_id_of(journals.read_journal(path))
        except (OSError, ValueError):
            key = None  # only a reset of everything can include an unreadable file
        if key in by_key:
            owned.append((accounts.slug(by_key[key]), _mark(path)))
        elif everything:
            owned.append(("unassigned", _mark(path)))

    folder = Path(chats.CHATS_DIR)
    names = [accounts.display_name(account) for account in selected]
    chat_files, titles = [], []
    readable = {chat.chat_id: chat for chat in chats.load_chats()[0]}
    for path in sorted(folder.glob("*.json")):
        chat = readable.get(path.stem)
        if not everything:
            if chat is None:
                continue
            # A chat that moved between accounts still shows the earlier one's figures.
            shown = any(name in entry["text"] for entry in chat.transcript for name in names)
            if chat.account_id not in by_key and not shown:
                continue
        chat_files.append(_mark(path))
        titles.append(chat.title if chat else path.name)

    backups = _backup_folder()
    saved = []
    if backups.is_dir() and not backups.is_symlink():
        saved = [_mark(path) for path in sorted(backups.rglob("*")) if not path.is_dir()]

    home = Path(journals.JOURNAL_DIR)
    other = []
    if home.is_dir():
        known = {backups, folder}
        other = [f"{path.name}/" for path in home.iterdir() if path.is_dir() and path not in known]
        if everything:
            known_files = set(journals.journal_paths())
            other += [path.name for path in home.glob("*.json") if path not in known_files]

    return ResetPlan(
        tuple(selected), everything, tuple(owned), tuple(chat_files), tuple(titles),
        tuple(saved), tuple(sorted(other)),
        tuple(rule.rule_id for rule in rules.list_rules() if everything or rule.scope in by_key),
    )


def preview(plan: ResetPlan, keep_journals: bool, delete_chats: bool, delete_backups: bool) -> str:
    """Say exactly what will happen, with counts."""
    who = _names(plan.selected) or "no accounts"
    if plan.everything:
        who = f"EVERYTHING ({who})"
    lines = [f"Reset {who}. This can't be undone."]
    lines.append(f"Accounts erased: {len(plan.selected)}")
    if plan.rule_ids:
        lines.append(f"Rules erased: {len(plan.rule_ids)}")
    lines.append(
        f"Journals {'moved to archive' if keep_journals else 'DELETED'}: {len(plan.journals)}"
    )
    if loose := sum(name == "unassigned" for name, _ in plan.journals):
        lines.append(f"  including {loose} without an account")
    lines.append(f"Chats {'DELETED' if delete_chats else 'closed, kept'}: {len(plan.chat_files)}")
    lines.append(
        f"Backup files {'DELETED' if delete_backups else 'kept'}: {len(plan.backup_files)}"
    )
    if plan.untouched:
        lines.append(f"Not touched: {', '.join(plan.untouched)}")
    return "\n".join(lines)


@dataclass(frozen=True)
class ResetResult:
    chat_ids: tuple[str, ...]
    chats_deleted: bool
    archive_folder: Path | None


def reset(
    plan: ResetPlan, *, typed: str, keep_journals: bool, delete_chats: bool, delete_backups: bool
) -> ResetResult:
    """Carry out a confirmed reset. Refuses if anything changed since the preview.

    The accounts are erased last, so if a file can't be moved or deleted they are still
    there and the reset can be run again.
    """
    if not plan.confirms(typed):
        raise ValueError(f"Type {plan.phrase} exactly. Nothing was changed.")
    keys = None if plan.everything else [account["account_key"] for account in plan.selected]
    Path(journals.JOURNAL_DIR).mkdir(parents=True, exist_ok=True)
    kept_in = None
    with journals.write_lock():
        if plan_reset(keys) != plan:
            raise RuntimeError(
                "Something changed after the preview, so nothing was erased. Start again."
            )
        try:
            if keep_journals and plan.journals:
                stamp = datetime.now(timezone.utc).strftime("%y%m%d-%H%M%S-%f")
                kept_in = Path(journals.JOURNAL_DIR) / "archive" / stamp
            for name, mark in plan.journals:
                if kept_in:
                    target = kept_in / name
                    target.mkdir(parents=True, exist_ok=True)
                    os.rename(mark.path, target / mark.path.name)
                else:
                    mark.path.unlink()
            if delete_chats:
                for mark in plan.chat_files:
                    mark.path.unlink()
            else:
                wanted = {mark.path.stem for mark in plan.chat_files}
                for chat in chats.load_chats()[0]:
                    if chat.chat_id in wanted:
                        chat.is_open = False
                        chats.save_chat(chat)
            if delete_backups and plan.backup_files:
                shutil.rmtree(_backup_folder())
            accounts.erase_accounts(keys)
        except (OSError, sqlite3.Error) as error:
            raise RuntimeError(
                f"The reset stopped part-way, and the accounts are still there: {error}. "
                "Run it again to finish."
            ) from None
    return ResetResult(
        tuple(mark.path.stem for mark in plan.chat_files), delete_chats, kept_in
    )


def result_text(plan: ResetPlan, result: ResetResult) -> str:
    text = f"Reset done: {_count(len(plan.selected), 'account')} erased."
    if result.archive_folder:
        text += (
            f" Journals are in archive/{result.archive_folder.name}/. "
            "Bring them back with /restore, or aria account restore-journals."
        )
    return text


@dataclass(frozen=True)
class KeptFolder:
    """One account's journals, as a reset put them in the archive."""

    stamp: str
    name: str
    ready: tuple[Path, ...]  # not in the journal folder, so they can come back
    already_back: int
    other_versions: int  # a different journal with that trade ID is in the way

    @property
    def ref(self) -> str:
        return f"{self.stamp}/{self.name}"

    @property
    def title(self) -> str:
        try:
            when = f"{datetime.strptime(self.stamp[:13], '%y%m%d-%H%M%S'):%d %b %H:%M} UTC"
        except ValueError:
            when = self.stamp
        return f"Journals: {self.name}, reset {when} ({len(self.ready)})"


def _without_account(path: Path) -> dict | None:
    try:
        journal = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(journal, dict) or not isinstance(journal.get("metadata"), dict):
        return None
    journal["metadata"].pop("account_id", None)
    return journal


def _real_folders(folder: Path) -> list[Path]:
    if not folder.is_dir() or folder.is_symlink():
        return []
    return sorted(
        (path for path in folder.iterdir() if path.is_dir() and not path.is_symlink()),
        key=lambda path: path.name,
    )


def kept_journals() -> list[KeptFolder]:
    """Return what resets kept, newest reset first. Nothing is changed."""
    home = Path(journals.JOURNAL_DIR)
    here = {journals.id_in_name(path.name): path for path in journals.journal_paths()}
    found = []
    for stamped in reversed(_real_folders(home / "archive")):
        if not _STAMP.fullmatch(stamped.name):
            continue
        for folder in _real_folders(stamped):
            ready, back, clashes = [], 0, 0
            for path in sorted(folder.glob("*.json")):
                trade_id = journals.id_in_name(path.name)
                if trade_id is None or path.is_symlink() or not path.is_file():
                    continue
                if (current := here.get(trade_id)) is None:
                    ready.append(path)
                elif current.name == path.name and (
                    (kept := _without_account(path)) is not None
                    and kept == _without_account(current)
                ):
                    back += 1
                else:
                    clashes += 1
            found.append(KeptFolder(stamped.name, folder.name, tuple(ready), back, clashes))
    return found


def returnable_journals() -> list[KeptFolder]:
    return [folder for folder in kept_journals() if folder.ready]


@dataclass(frozen=True)
class BroughtBack:
    moved: int
    left: tuple[str, ...]
    to_assign: list[journal_scan.Group]  # only these are asked about, not older unassigned ones

    @property
    def text(self) -> str:
        text = f"{_count(self.moved, 'journal')} brought back."
        if self.left:
            text += f" {len(self.left)} left in the archive: {'; '.join(self.left[:3])}"
            if len(self.left) > 3:
                text += f"; and {len(self.left) - 3} more"
        return text


def bring_back(refs: list[str]) -> BroughtBack:
    """Move kept journals back. Never replaces a file."""
    home = Path(journals.JOURNAL_DIR)
    moved, left, came_from = [], [], {}
    with journals.write_lock():
        chosen = [folder for folder in kept_journals() if folder.ref in refs]
        for folder in chosen:
            for path in folder.ready:
                # Checked again, as two resets can have kept the same trade.
                if any(home.glob(f"{journals.id_in_name(path.name)}-*.json")):
                    left.append(f"{path.name}: that trade is already there")
                    continue
                target = home / path.name
                try:
                    os.rename(path, target)
                except OSError as error:
                    left.append(f"{path.name}: {error}")
                    continue
                moved.append(target)
                came_from[target] = folder.name
            for empty in (
                home / "archive" / folder.stamp / folder.name,
                home / "archive" / folder.stamp,
            ):
                if empty.is_dir() and not any(empty.iterdir()):
                    empty.rmdir()
    waiting: dict[str, list[journal_scan.Found]] = {}
    for group in journal_scan.scan().groups:
        for item in group.items:
            name = came_from.get(item.path)
            # Journals with no account when reset come back with none.
            if name and name != "unassigned":
                waiting.setdefault(name, []).append(item)
    to_assign = []
    for name, items in waiting.items():
        _, kind, label = journal_scan.classify(name)
        to_assign.append(journal_scan.Group(f"brought back from {name}", items, kind, label))
    return BroughtBack(len(moved), tuple(left), to_assign)
