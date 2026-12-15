"""The account questions for ``aria chat --plain`` and ``aria account assign``."""

from aria import account_repository as accounts
from aria import console, journal_scan, prompts


class ReviewStopped(RuntimeError):
    """Raised when the user stops part-way, after some answers may have been saved."""


def _ask_account(
    title: str, group: journal_scan.Group, *, one_by_one: bool = False
) -> dict | str | None:
    """Return an account, "each" to go one by one, or ``None`` for not now."""
    found = accounts.list_accounts()
    actions: list = list(found)
    options = [accounts.display_name(account) for account in found]
    suggested = group.suggested_account(found)
    default = found.index(suggested) if suggested else None

    new = "+ New account"
    if group.kind and not suggested:
        new += f" ({group.kind.upper()} · {group.label})"
        default = len(options)
    options.append(new)
    actions.append("new")
    if one_by_one and len(group.items) > 1:
        options.append("Review one by one")
        actions.append("each")
    options.append("Not now")
    actions.append(None)

    action = actions[prompts.choose(title, options, default=default)]
    if action == "new":
        return prompts.ask_new_account(group.starting_values())
    return action


def _save(items: list[journal_scan.Found], account: dict) -> None:
    saved, problems = journal_scan.assign(items, account["account_key"])
    console.show(f"{saved} assigned to {accounts.display_name(account)}.")
    for problem in problems:
        console.show(f"Not changed: {problem}")


def review(found: journal_scan.Scan | None = None) -> journal_scan.Scan:
    """Ask about every unassigned group, then return a fresh scan."""
    found = found or journal_scan.scan()
    for problem in found.problems:
        console.show(f"Couldn't read {problem}")
    if not found.groups:
        return found
    console.show(f"Journals without an account: {found.unassigned} of {found.read}.")
    try:
        for number, group in enumerate(found.groups, 1):
            title = (
                f"\n[{number}/{len(found.groups)}] {group.count}, {group.title}\n"
                f"{journal_scan.describe(group)}\nWhose are they?"
            )
            answer = _ask_account(title, group, one_by_one=True)
            if answer == "each":
                for item in group.items:
                    single = journal_scan.Group(group.title, [item], group.kind, group.label)
                    account = _ask_account(f"\n{journal_scan.describe_one(item)}", single)
                    if account:
                        _save([item], account)
            elif answer:
                _save(group.items, answer)
    except (EOFError, KeyboardInterrupt):
        raise ReviewStopped(
            "Stopped. Answers already given are saved; the rest stay unassigned."
        ) from None
    after = journal_scan.scan()
    if after.unassigned:
        console.show(
            f"Left unassigned: {after.unassigned}. Not counted in any account, "
            "and I'll ask again next time."
        )
    return after


def choose_chat_account() -> dict:
    found = accounts.list_accounts()
    if len(found) == 1:
        return found[0]
    names = [accounts.display_name(account) for account in found]
    return found[prompts.choose("Which account is this chat for?", names)]
