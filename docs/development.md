# Development

Requires Python 3.12 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

The tests run on every push and pull request through GitHub Actions. They never start
Ollama, Claude Code or Codex, and never touch `data/user/`.

## Repository structure

```text
aria/
├── .github/workflows/tests.yml  # runs the tests on GitHub
├── data/
│   ├── dummy/                  # one synthetic example journal
│   ├── user/                   # your personal data, ignored by Git
│   └── README.md
├── docs/                       # the guides; PHASES.md is the roadmap
├── src/
│   └── aria/
│       ├── local/database.py   # SQLite setup and migrations
│       ├── tui/                # the terminal app: layout, pop-ups, colours, mascots
│       ├── sql/                # schema, migrations and demo data
│       ├── account_admin.py    # archive, restore and reset
│       ├── account_repository.py
│       ├── account_scope.py    # which account a message is about
│       ├── account_setup.py    # account questions without the app
│       ├── agents.py           # reviews and questions for Claude Code and Codex
│       ├── analysis.py         # performance statistics
│       ├── assistant.py        # chat through Ollama
│       ├── chats.py            # saved chats
│       ├── cli.py              # terminal commands
│       ├── closing.py          # closing a position from chat
│       ├── console.py          # shows results and asks questions, in the app or as text
│       ├── currencies.py
│       ├── dashboard.py        # dashboard figures, as text for chat and commands
│       ├── exchange_rates.py
│       ├── forex.py            # currency pairs: units, lots and rates
│       ├── insight_questions.py # spots questions that insights answer
│       ├── insight_report.py   # insights in words and tables
│       ├── insights.py         # compares accounts, strategies, times and instruments
│       ├── instrument_repository.py
│       ├── journal.py          # journal files
│       ├── instrument_text.py  # reads instrument details written in plain words
│       ├── journal_scan.py     # finds journals without an account
│       ├── logging_config.py
│       ├── main.py
│       ├── luck.py             # how often luck alone explains a difference
│       ├── paths.py            # keeps ARIA's data inside this folder
│       ├── periods.py          # date periods in plain English
│       ├── plot.py             # the braille line graph
│       ├── position_calculator.py
│       ├── positions.py        # open positions and their margin
│       ├── prompts.py          # questions asked in the terminal
│       ├── rule_book.py        # rule questions, warnings and reports
│       ├── rule_checks.py      # checks trades against rules
│       ├── rule_text.py        # reads rules written in English
│       ├── rules.py            # the kinds of rule and how they are saved
│       ├── strategy_groups.py  # the short list of strategies you approve
│       └── tools.py            # actions the chat model can request
├── tests/
├── .env.example
├── LICENSE
├── pyproject.toml
└── README.md
```
