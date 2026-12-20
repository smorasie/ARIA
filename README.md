# ARIA

AI Research & Investment Assistant.

ARIA is a local, terminal-based assistant for trade planning, position
sizing, risk management, journaling and trade analysis.

## ARIA never trades

ARIA is for analysis only. It does not place, change or cancel orders, and it
will never connect to a broker's order-placement functions. Every trading
decision and every order stays with the user.

## What ARIA is for

- **Position sizing:** how many contracts or units to trade within the risk limit
- **Performance:** what the expectancy of a strategy is
- **Pattern review:** which strategy works best at which time, based on past trades
- **Deeper analysis:** sending selected data to Claude Code and Codex

Calculations such as position sizing, risk and expectancy are performed by
deterministic Python code rather than by an AI model.

## Current status

Phase 4 — Conversation and terminal experience. See [docs/PHASES.md](docs/PHASES.md) for the full roadmap.

ARIA can size futures positions, keep the journal, check your trading rules, graph your gains, compare your accounts and report your performance, in
plain English or with commands. Second opinions from outside AI tools are not built yet.

## Getting started

ARIA runs on [Ollama](https://ollama.com), so conversations stay on this machine. After
following the development setup below, make the `aria` command available once:

```bash
ln -s "$PWD/.venv/bin/aria" ~/.local/bin/aria
```

Then, from this folder, type:

```bash
aria
```

The first time, a window asks for your name and your first account: paper or live,
currency, balance, risk per trade and margin cap. ARIA remembers them. If an account's
balance hasn't been updated for a week, ARIA asks for the current figure.

After updating to a version with new requirements, run the install command from the
development setup again.

## Accounts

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

## Dashboard

`F5`, `/dashboard` or "show my dashboard" opens one account's gains as a graph, with a
summary: win rate, profit factor, average win and loss, R, the biggest fall and broken rules.
Each period starts from zero and never earlier than the account's first trade.

| Key | Action |
|---|---|
| `1` to `6` | Last 7 days, 2 weeks, 1 month, 3 months, 6 months, 1 year |
| `0` | All, from the first trade (shown first) |
| `/` | Type any period |
| `a` | Next account. No chat's account changes |
| `←` `→` or the mouse | Pick out a trade on the graph |
| `t` | The trades as a list |
| `Esc` | Back |

A typed period can be a length (`10 days`, `6w`, `3 months`), dates (`since 1 Dec`,
`1 to 14 Dec`, `14/12`), or a name (`today`, `this week`, `last month`, `November`,
`this year`, `all`). Reports in chat understand periods too, as in "how did I do in the last 2 weeks".
A date without a year is the most recent one, and numbers put the day first.

- "last week" is the last 7 days and "last month" is the calendar month before this one.
- A trade counts on the day it opened, as in reports, and is drawn when it closed. Trades
  without times are placed by trade ID, and ARIA says how many.
- The balance line is the account's now, whatever the period. If its change since the start
  differs from the journals' total, ARIA says by how much.

In a terminal, `aria dashboard` asks for the period, or takes one:
`aria dashboard last 2 weeks --account live-us`.

## Insights across accounts

Ask in your own words in any chat, type `/insights`, or run `aria insights`.

| Ask | Or type |
|---|---|
| Which account is doing best? | `/insights accounts` |
| What is my winning strategy so far? | `/insights strategy` |
| What time of day do I trade best? | `/insights time` |
| Which instrument works for me? | `/insights instrument` |
| How long are my positions open? | `/insights holding` |
| Find simple winning correlations | `/insights patterns` |
| What costs me most? | `/insights habits` |
| Everything | `/insights full` |

Any period works: "best strategy in the last 2 weeks", `/insights time since 1 Dec`.
Name an account ("winning strategy in TWR"), or say live or paper, to look at only that.

How ARIA decides, always in Python:

- **Best account:** ranked by R, the result against the money risked, as money favours the
  biggest account. An account needs 5 trades. Return is each result against the balance it
  was traded on, compounded, so deposits and withdrawals don't count.
- **Paper and live** are compared, never put in one group.
- **Luck:** a pattern needs luck to explain it less than 5% of the time, counting
  everything checked. Results are only shuffled within an account, so a good account can't
  make its hour or strategy look good. It needs 15 trades on each side to "hold up".
- **Traps are named:** groups that are negative only because losses went past the risk
  limit, and groups that are the same trades, so they can't be told apart.
- **Long strategy names:** say "group my strategies". ARIA suggests a short list and saves
  only what you approve, in `data/user/settings/`. Journals and rules keep the exact names.
  "show strategy groups" and "clear strategy groups" do what they say.

## Trading rules

You create rules in English, from a menu (`F4`, or `/rules`) or with `aria rules`.

```text
add a rule: max 3 trades a day for all accounts
keep me to my risk limit
show my rules
change rule 2 to risk no more than 1% per trade
pause rule 2
resume rule 2
delete rule 2
```

| Rule | Say |
|---|---|
| Trades per day or week | max 3 trades a day |
| Losses per day, or in a row | stop after 2 losses in a row |
| Break after a loss | wait 15 minutes after a loss |
| Loss per day or week | max daily loss 2% |
| Risk per trade | stay within my risk limit |
| Loss on one trade | no loss bigger than my risk limit |
| Margin | stay within my margin cap |
| Contracts | max 5 contracts |
| Size against the plan | stick to planned size |
| Stop | always use a stop |
| Reward to risk | minimum 2R |
| Strategies | only use strategies Pullback, Breakthrough |
| Instruments | only trade instruments MES, FDX |
| Hours (UTC) and days | only trade between 14:30 and 16:30, no trading on Fridays |
| Time in a trade | hold no longer than 30 minutes |
| Anything else | your own words: ARIA asks you yes or no |

End a rule with "on MES" or a strategy ARIA knows, such as "for Scalping", to limit it.
A rule covers one account, every live account, every paper account or all of them.
Before saving, ARIA shows what it understood and how many past trades it would flag.

- **Planning:** ARIA warns, or asks first with Enter meaning no, as you chose for that rule.
  Today's other open plans count as trades. A what-if only warns.
- **Closing:** the trade is always saved, then ARIA says what it broke.
- **Past trades:** the report and the Rules panel flag breaks, and trade lists mark them.
  An asterisk means it happened before you set the rule. History is judged by today's rules.

Percentages and "my risk limit" use the balance and limit saved in each trade's journal.
Risk includes a fill further from the stop than planned. Weeks start on Monday, and days
and times are UTC. If a journal lacks what a rule needs, ARIA says it can't check instead
of guessing. Strategy names must match your list, ignoring case and punctuation. Rules
only see what you record, and ARIA can't stop a trade at your broker.

## The app

The header shows Ollama status and UTC time. On wide terminals, your trading overview
is on the left, the conversation is in the middle, and your chats are on the right.
On compact terminals, `Ctrl+B` cycles through the conversation, chats and trading overview.

Keep a separate chat for each subject, such as DAX, USDGBP or Revision. ARIA uses the name
as the subject, and each chat only remembers its own messages. Chats on the same account
share its journals and results. Closing a chat keeps it: select it under "Closed" to
open it again. Chats are saved in `data/user/chats/`.

| Key | Action |
|---|---|
| `Enter` / `Ctrl+J` | Send / add a line |
| `Ctrl+N` | New chat |
| `Ctrl+W` | Close the chat |
| `F2` | Rename the chat |
| `F3` | Accounts: switch, add, edit, review, archive, restore, reset |
| `F4` | Rules: see breaks, add, change, pause, delete |
| `F5` | Dashboard: a graph of your gains |
| `Ctrl+Up` / `Ctrl+Down` | Previous / next chat |
| `Ctrl+B` | Toggle the overview on wide terminals, swap side panels on narrower terminals, or cycle views on compact terminals |
| `Esc` | Cancel ARIA's question |
| `Ctrl+Q` | Quit |

The mouse works too. The theme is in `src/aria/tui/theme.py`, and the animated
braille mascot above the chat list is in `src/aria/tui/braille_mascot.py`.
For a simple text chat, use `aria chat --plain`.

## Staying in this folder

ARIA only runs inside this folder, and refuses to start anywhere else. Its database and
journals are kept in `data/user/`. The chat model has no way to name a file or folder, and
ARIA only connects to Ollama on this machine.

This limits what ARIA does. It isn't an operating system sandbox.

## Talking to ARIA

Talk normally. The values below are made up.

```text
Add TEST, name Example Future, priced in EUR, multiplier 1, tick size 1, margin 500
Thinking of shorting TEST at 20000, stop 20020, target 19950. How many contracts?
Closed it. Got in at 20004 at 09:10, out at 19960 at 09:40, 5 contracts.
- Waited for confirmation
- Took profit early
I decided not to take it, the spread was too wide
Delete journal 261201-0930
What's my expectancy?
Look at last month. Which strategy worked best, and when?
My account is 10500 now
```

If an instrument isn't saved yet, ARIA keeps your plan and asks only for what is missing.
Send the details as plain words or pasted JSON; extra fields are ignored, and the name is
optional. The plan is sized as soon as the instrument is saved.

**Forex.** Name any pair of ISO 4217 currencies, such as EURUSD or GBP/JPY; nothing has to be
saved. Size is in units of the first currency (100,000 is a lot). Risk and results are in the
account's currency. ARIA asks for an exchange rate only when your currency isn't in the pair.
Leverage is 30:1 for pairs of major currencies and 20:1 for others. Say `spread 1.2` pips, or use
`--spread`, to include it in the risk.

**Live positions.** A plan is only an idea. When you open the position, say `go live
<trade ID>` or run `aria live`. ARIA asks how many contracts you opened, at what price and
when, with the planned values as defaults. One account can't
hold a long and a short live on the same instrument. Plans in either direction are fine.
A live trade can't be deleted or marked not taken: close it.
To close a position, say `close position` or `close <trade ID>` and ARIA asks for the price
and time. If you made a plan live by mistake, say `back to plan <trade ID>` or run `aria back-to-plan`.
ARIA warns when the margin of your live positions plus a new one would pass the account's
margin cap, both when planning and before going live (where Enter then means no).
It won't let a position go live if the balance not already held as margin can't cover it.
If your balance is wrong, update it with F3 first.

The model only talks. Python does all the calculations, refuses figures you did not
state, and asks you to confirm before anything is saved. **A trade isn't saved until you
see a `Journal created` or `Trade closed` line.**

To permanently delete an open journal, copy its trade ID from **Open Plans**
and type `delete journal <trade ID>` in chat. ARIA shows the plan and asks
you to confirm. Only open plans can be deleted.

Use another model with `aria chat --model NAME` or the `ARIA_MODEL` environment
variable.

## Currencies

Each account has a home currency, and its journals and earnings are in that
currency. Margin is entered in your home currency too. ARIA never looks up exchange
rates: if a rate is missing or more than 12 hours old, it asks you for the current one.

Accounts can have different home currencies and their own risk per trade. An instrument's
margin is saved once; for an account in another currency ARIA converts it, asking for that
rate if needed. To change one account's risk: `aria setup --account NAME --risk-percent 10`.

## Using commands

Everything can also be done with commands, without Ollama.

```bash
.venv/bin/aria setup --kind paper --account-size 10000 --risk-percent 1 --home-currency GBP
.venv/bin/aria account add
.venv/bin/aria account list
.venv/bin/aria account assign
.venv/bin/aria account archive live-us
.venv/bin/aria account restore live-us
.venv/bin/aria account restore-journals
.venv/bin/aria account reset live-us      # or --all
.venv/bin/aria instrument add TEST --name "Example Future" --quote-currency EUR \
    --multiplier 1 --tick-size 1 --margin 500 --commission 2 --slippage-ticks 2
.venv/bin/aria rate EUR 0.8
.venv/bin/aria plan TEST --entry 20000 --stop 20020 --target 19950
.venv/bin/aria close
.venv/bin/aria skip
.venv/bin/aria delete 261201-0930
.venv/bin/aria stats --last-month
.venv/bin/aria dashboard last 2 weeks
.venv/bin/aria insights                   # or: accounts, strategy, time, full, groups
.venv/bin/aria insights strategy last 3 months
.venv/bin/aria rules
.venv/bin/aria rules add max 3 trades a day --account live-us
.venv/bin/aria rules change 1 max 4 trades a day
.venv/bin/aria rules pause 1              # or resume, delete
```

With several accounts, add `--account NAME`, such as `--account live-us`. `aria stats`
without it reports each account separately.

`aria plan` creates `data/user/YYMMDD-HHMM-{instrument}.json`, using UTC time. A second
plan in the same minute gets an ID ending `.2`. Add
`--no-journal` to only calculate, or `--notes` to also enter your analysis.
`aria close` asks for the prices, times, P&L and your final thoughts. `aria skip` marks a
plan you decided not to take, so it stays out of your results.

## Performance

Results are calculated by Python from closed journals, in your home currency. Expectancy is
your average net result per trade. Expectancy in R divides each result by the planned risk,
so it only covers trades with a planned stop.

ARIA won't name a best strategy and time until a group has at least 5 trades, and it warns
you when the overall sample is under 30 trades.

## Development setup

Requires Python 3.12 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

## Repository structure

```text
aria/
├── data/
│   ├── dummy/                  # synthetic data for development and testing
│   ├── user/                   # local personal data, ignored by Git
│   └── README.md
├── docs/
│   └── PHASES.md               # project roadmap
├── src/
│   └── aria/
│       ├── local/database.py   # SQLite setup and migrations
│       ├── tui/                # the terminal app: layout, pop-ups, colours and logo
│       ├── sql/                # schema, migrations and demo data
│       ├── account_admin.py    # archive, restore and reset
│       ├── account_repository.py
│       ├── account_scope.py    # which account a message is about
│       ├── account_setup.py    # account questions without the app
│       ├── analysis.py         # performance statistics
│       ├── assistant.py        # chat through Ollama
│       ├── chats.py            # saved chats
│       ├── cli.py              # terminal commands
│       ├── console.py          # shows results and asks questions, in the app or as text
│       ├── dashboard.py        # dashboard figures, as text for chat and commands
│       ├── exchange_rates.py
│       ├── insight_questions.py # spots questions that insights answer
│       ├── insight_report.py   # insights in words and tables
│       ├── insights.py         # compares accounts, strategies, times and instruments
│       ├── instrument_repository.py
│       ├── journal.py          # journal files
│       ├── journal_scan.py     # finds journals without an account
│       ├── logging_config.py
│       ├── luck.py             # how often luck alone explains a difference
│       ├── main.py
│       ├── paths.py            # keeps ARIA's data inside this folder
│       ├── periods.py          # date periods in plain English
│       ├── plot.py             # the braille line graph
│       ├── position_calculator.py
│       ├── prompts.py          # questions asked in the terminal
│       ├── rule_book.py        # rule questions, warnings and reports
│       ├── rule_checks.py      # checks trades against rules
│       ├── rule_text.py        # reads rules written in English
│       ├── rules.py            # the kinds of rule and how they are saved
│       ├── strategy_groups.py  # the short list of strategies you approve
│       └── tools.py            # actions the chat model can request
├── tests/
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```
