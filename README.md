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

ARIA can size futures positions and keep the journal from the terminal. AI
features are not connected yet.

## Using ARIA

Set up your account and contract once. The example values below are made up; use
your broker's figures.

```bash
.venv/bin/aria setup --account-size 10000 --risk-percent 1 --currency GBP
.venv/bin/aria instrument add TEST --name "Example Future" --quote-currency EUR \
    --multiplier 1 --tick-size 1 --margin 500 --commission 2 --slippage-ticks 2
```

Size a position. This creates `data/user/YYMMDD-HHMM-{instrument}.json`, using UTC
time. `--rate` is the account currency per 1 unit of the contract's currency.

```bash
.venv/bin/aria plan TEST --entry 20000 --stop 20020 --target 19950 --rate 0.8
```

Add `--no-journal` to only calculate, or `--notes` to also enter your analysis.

Record the result when the trade is closed. ARIA asks for the prices, times, P&L
and your final thoughts.

```bash
.venv/bin/aria close
```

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
│       ├── cli.py              # terminal commands
│       ├── instrument_repository.py
│       ├── journal.py          # journal files
│       ├── logging_config.py
│       ├── main.py
│       └── position_calculator.py
├── tests/
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```
