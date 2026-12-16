"""A short list of strategies the user approves, so insights can compare them.

Journals are never edited and rules still match the exact names. Groups are only used
by insights, and are kept in ``data/user/settings/strategy-groups.json``.
"""

import json
import os
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path

from aria import account_repository as accounts
from aria import analysis, console, prompts, rules
from aria import journal as journals

MAX_NAME = 40
_REVERSAL = re.compile(r"\bfailed|revers|rebound|reclaim|counter|\bfade")
_SCALP = re.compile(r"scalp")
_FAMILIES = (
    ("Pullback", re.compile(r"pull[ -]?back")),
    ("Breakthrough", re.compile(r"break[ -]?(?:out|through|down)")),
    ("Trend continuation", re.compile(r"continuation|momentum|trend[ -]follow")),
)


class GroupsUnreadableError(ValueError):
    """Raised when the saved groups can't be read."""


def _path() -> Path:
    return Path(journals.JOURNAL_DIR) / "settings" / "strategy-groups.json"


def load() -> dict[str, str]:
    """Return each saved name's group, keyed without case or punctuation."""
    try:
        saved = json.loads(_path().read_text(encoding="utf-8"))["groups"]
        valid = all(
            isinstance(name, str) and isinstance(group, str) and rules.plain(group)
            for name, group in saved.items()
        )
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise GroupsUnreadableError("Your strategy groups file couldn't be read.")
    return {rules.plain(name): group for name, group in saved.items()}


def grouping(saved: dict[str, str]) -> Callable[[str], str] | None:
    if not saved:
        return None
    return lambda name: saved.get(rules.plain(name), name)


def _save(groups: dict[str, str]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    text = json.dumps({"groups": groups}, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def suggest(name: str) -> str:
    """Suggest a family from the words. It is only used once the user approves it."""
    head = re.split(r"[(;]", name)[0].casefold()
    if _REVERSAL.search(head):
        return "Reversal"
    if _SCALP.search(head):
        return "Scalping"
    first = [(found.start(), family) for family, words in _FAMILIES if (found := words.search(head))]
    if first:
        return min(first)[1]
    return " ".join(name.split())[:MAX_NAME].strip() or name


def names_used() -> list[tuple[str, int]]:
    """Return every strategy name in the accounts in use, with how many trades have it."""
    keys = {account["account_key"] for account in accounts.list_accounts()}
    counts: Counter = Counter()
    spellings: dict[str, Counter] = defaultdict(Counter)
    for trade in analysis.load_journal_data().trades:
        if trade.account_id in keys and trade.strategy != analysis.NO_STRATEGY:
            key = rules.plain(trade.strategy) or trade.strategy
            counts[key] += 1
            spellings[key][trade.strategy] += 1
    return [(spellings[key].most_common(1)[0][0], count) for key, count in counts.items()]


def _listing(used: list[tuple[str, int]], groups: dict[str, str]) -> list[str]:
    """Show the groups, numbering every name. Return the names in that order."""
    totals: Counter = Counter()
    for name, count in used:
        totals[groups[name]] += count
    lines, ordered = ["### Strategy groups"], []
    for group, total in sorted(totals.items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"{group} ({total} {'trade' if total == 1 else 'trades'})")
        for name, count in used:
            if groups[name] == group:
                ordered.append(name)
                shown = name if len(name) <= 56 else f"{name[:55]}…"
                lines.append(f"  {len(ordered):>2}. {shown} ({count})")
    console.show("\n".join(lines))
    return ordered


def _group_name(text: str) -> str:
    name = " ".join(text.split())
    if not rules.plain(name) or not name.isprintable() or len(name) > MAX_NAME:
        raise ValueError(f"A group's name is 1 to {MAX_NAME} characters, with a letter or digit.")
    return name


def _existing(name: str, groups: dict[str, str]) -> str:
    same = (group for group in groups.values() if rules.plain(group) == rules.plain(name))
    return next(same, name)


def arrange() -> str:
    """Suggest groups, let the user change them, and save only what they approve."""
    used = names_used()
    if not used:
        return "No trades have a strategy to group yet."
    try:
        saved = load()
    except GroupsUnreadableError as error:
        console.show(f"{error} These are fresh suggestions.")
        saved = {}
    groups = {name: saved.get(rules.plain(name)) or suggest(name) for name, _ in used}
    while True:
        ordered = _listing(used, groups)
        picked = prompts.choose(
            "Are these groups right? Your journals aren't edited.",
            ["Save these groups", "Move a name to another group", "Rename a group", "Cancel"],
        )
        if picked == 0:
            _save(groups)
            return f"Saved {len(set(groups.values()))} strategy groups. Insights now use them."
        if picked == 3:
            return "OK, no groups were changed."
        if picked == 1:
            def which(text: str) -> str:
                if not text.isdecimal() or not 1 <= int(text) <= len(ordered):
                    raise ValueError(f"Choose a number from 1 to {len(ordered)}.")
                return ordered[int(text) - 1]

            name = prompts.ask_until_valid("The number of the name to move", which)
            known = ", ".join(sorted(set(groups.values())))
            target = prompts.ask_until_valid(f"To which group? ({known}, or a new one)", _group_name)
            groups[name] = _existing(target, groups)
        else:
            current = sorted(set(groups.values()))
            old = current[prompts.choose("Which group?", current)]
            new = _existing(prompts.ask_until_valid("Its new name", _group_name), groups)
            if rules.plain(new) == rules.plain(old):
                new = old
            groups = {name: new if group == old else group for name, group in groups.items()}


def show() -> str:
    saved = load()
    if not saved:
        return 'There are no strategy groups yet. Say "group my strategies" to make some.'
    used = names_used()
    _listing(used, {name: saved.get(rules.plain(name), name) for name, _ in used})
    return 'Those are used only by insights. Say "group my strategies" to change them.'


def clear() -> str:
    if not _path().exists():
        return "There are no strategy groups to clear."
    if not prompts.confirm("Clear your strategy groups? Journals aren't changed.", default=False):
        return "OK, I kept them."
    _path().unlink(missing_ok=True)
    return "Strategy groups cleared. Insights use each name as written."
