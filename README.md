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

Phase 2 — Trade journal. See [docs/PHASES.md](docs/PHASES.md) for the full roadmap.

ARIA can size futures positions and keep the journal, in plain English or with
commands. Statistics and second opinions from outside AI tools are not built yet.

## Talking to ARIA

ARIA runs on [Ollama](https://ollama.com), so conversations stay on this machine.
Start Ollama, then run:

```bash
.venv/bin/aria
```

Then talk normally. The values below are made up.

```text
My account is 10000 GBP and I risk 1 percent per trade
Add TEST, name Example Future, priced in EUR, multiplier 1, tick size 1, margin 500
Thinking of shorting TEST at 20000, stop 20020, target 19950. How many contracts?
Closed it. Got in at 20004 at 09:10, out at 19960 at 09:40, 5 contracts.
- Waited for confirmation
- Took profit early
```

The model only talks. Python does all the calculations, refuses figures you did not
state, and asks you to confirm before anything is saved. **Nothing is saved until you
see a `Journal created` or `Trade closed` line.**

Use another model with `aria chat --model NAME` or the `ARIA_MODEL` environment
variable.

## Currencies

Your home currency is set when you set up your account, and journals are in that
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
```

`aria plan` creates `data/user/YYMMDD-HHMM-{instrument}.json`, using UTC time. Add
`--no-journal` to only calculate, or `--notes` to also enter your analysis.
`aria close` asks for the prices, times, P&L and your final thoughts.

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
│       ├── sql/                # schema, migrations and demo data
│       ├── account_repository.py
│       ├── assistant.py        # chat through Ollama
│       ├── cli.py              # terminal commands
│       ├── exchange_rates.py
│       ├── instrument_repository.py
│       ├── journal.py          # journal files
│       ├── logging_config.py
│       ├── main.py
│       ├── position_calculator.py
│       ├── prompts.py          # questions asked in the terminal
│       └── tools.py            # actions the chat model can request
├── tests/
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```
