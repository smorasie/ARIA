# Accounts

You can have several accounts. Each is paper or live and has its own balance, risk and
margin cap. Every journal belongs to one account, and so does every chat.

**Earned or lost** is the balance now minus the start balance, which you set for each
account with `F3`, in chat ("my start balance is 5000") or with
`aria setup --start-balance`. When you close a trade, ARIA shows the balance before and
after and asks before changing it. Enter means no for a live account, and also when you
set the balance after that trade closed, as it may already include it. A deposit or withdrawal needs the start balance adjusting too. "All trades" in
the results panel is the total of the journals, which can cover an earlier balance period.

- **At startup,** the loading screen reads your journals and lists any file it can't read.
  For journals without an account it asks whose they are, one question per group. A label
  such as `live-us` is only ever a suggestion. "Not now" leaves them out of every
  account's results until you answer.
- **In a chat,** plans, closes, balance updates, trade lists and results use that chat's
  account. The model can't choose or change it. `F3` changes it, adds or edits an account,
  and reopens the questions about unassigned journals. Changing a chat's account makes
  ARIA forget that chat's earlier messages, though you still see them.
- **Saving to a live account** needs a `y`. Pressing Enter means no.
- **Paper and live results** are never added together.

Before its first upgrade to accounts, ARIA copies the database, journals and chats to
`data/user/backups/`, and again before each later database upgrade. It also keeps a copy of each journal before recording its account.
Older versions of ARIA can't open the upgraded database. To go back, close ARIA and copy
the contents of that upgrade's `before-v…` backup folder back into `data/user/`.

### Archive and reset

Use `F3`, or type `/archive`, `/restore` or `/reset` on its own in the app. The model
can't do any of them.

- **Archive** hides one or more accounts and makes them read-only. Their journals are
  kept out of totals and their chats are closed and kept. Restore them at any time.
- **Reset** permanently erases one, several or all accounts. ARIA asks separately whether
  to keep or delete their journals, chats and the backups, shows the exact counts, then
  needs the account's name typed. Kept journals move to `data/user/archive/`. Backups hold
  every account, so they are kept or deleted together. Resetting everything also takes
  journals without an account, and asks you to set up again. Other folders in
  `data/user/` are never touched. Resetting an account also erases the rules that were
  only for it. Resetting everything erases every rule.
- **Bring back journals** that a reset kept with `/restore`, `F3` or
  `aria account restore-journals`. Then ARIA asks whose they are. A journal is never
  replaced: one already back, or changed since, stays in the archive.
