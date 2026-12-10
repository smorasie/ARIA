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

Phase 1 — Trade planning in the terminal. See [docs/PHASES.md](docs/PHASES.md)
for the full roadmap.

ARIA has no user interface yet. The calculator, database and account profile
are implemented and tested, but they can only be used from Python for now.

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
│       ├── logging_config.py
│       ├── main.py
│       └── position_calculator.py
├── tests/
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```
