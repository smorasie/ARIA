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

ARIA can size futures positions, keep the journal and report your performance, in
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

The first time, a window asks for your name, account currency, account size and risk per
trade, and ARIA remembers them. You won't be asked again. If your account size hasn't been
updated for a week, ARIA asks for the current figure.

After updating to a version with new requirements, run the install command from the
development setup again.

## The app

Your account, results and open plans are on the left, the chat is in the middle, and the
logo and your chats are on the right.

Keep a separate chat for each subject, such as DAX, USDGBP or Revision. ARIA uses the name
as the subject, and each chat only remembers its own messages. Your account, journals and
results are shared by all of them. Closing a chat keeps it: select it under "Closed" to
open it again. Chats are saved in `data/user/chats/`.

| Key | Action |
|---|---|
| `Enter` / `Ctrl+J` | Send / add a line |
| `Ctrl+N` | New chat |
| `Ctrl+W` | Close the chat |
| `F2` | Rename the chat |
| `Ctrl+Up` / `Ctrl+Down` | Previous / next chat |
| `Ctrl+B` | Hide the left panel, or swap panels on a narrow terminal |
| `Esc` | Cancel ARIA's question |
| `Ctrl+Q` | Quit |

The mouse works too. The colours are in `src/aria/tui/theme.py` and the logo is in
`src/aria/tui/logo.py`. For a simple text chat, use `aria chat --plain`.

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
What's my expectancy?
Look at last month. Which strategy worked best, and when?
My account is 10500 now
```

The model only talks. Python does all the calculations, refuses figures you did not
state, and asks you to confirm before anything is saved. **A trade isn't saved until you
see a `Journal created` or `Trade closed` line.**

Use another model with `aria chat --model NAME` or the `ARIA_MODEL` environment
variable.

## Currencies

Your home currency is set on the first run, and journals and earnings are in that
currency. Margin is entered in your home currency too. ARIA never looks up exchange
rates: if a rate is missing or more than 12 hours old, it asks you for the current one.

## Using commands

Everything can also be done with commands, without Ollama.

```bash
.venv/bin/aria setup --account-size 10000 --risk-percent 1 --home-currency GBP
.venv/bin/aria instrument add TEST --name "Example Future" --quote-currency EUR \
    --multiplier 1 --tick-size 1 --margin 500 --commission 2 --slippage-ticks 2
.venv/bin/aria rate EUR 0.8
.venv/bin/aria plan TEST --entry 20000 --stop 20020 --target 19950
.venv/bin/aria close
.venv/bin/aria skip
.venv/bin/aria stats --last-month
```

`aria plan` creates `data/user/YYMMDD-HHMM-{instrument}.json`, using UTC time. Add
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
│       ├── account_repository.py
│       ├── analysis.py         # performance statistics
│       ├── assistant.py        # chat through Ollama
│       ├── chats.py            # saved chats
│       ├── cli.py              # terminal commands
│       ├── console.py          # shows results and asks questions, in the app or as text
│       ├── exchange_rates.py
│       ├── instrument_repository.py
│       ├── journal.py          # journal files
│       ├── logging_config.py
│       ├── main.py
│       ├── paths.py            # keeps ARIA's data inside this folder
│       ├── position_calculator.py
│       ├── prompts.py          # questions asked in the terminal
│       └── tools.py            # actions the chat model can request
├── tests/
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```
