# ARIA

AI Research & Investment Assistant. A local, terminal-based assistant for trade
planning, position sizing, risk management, journaling and trade analysis, for
futures and forex.

## ARIA never trades

ARIA is for analysis only. It does not place, change or cancel orders, and it will
never connect to a broker's order-placement functions. Every trading decision and
every order stays with you.

## What it does

- **Position sizing** for futures and currency pairs, within your risk limit
- **Journals** for every plan and trade, with your closing thoughts, mistakes,
  feelings and lessons
- **Several accounts**, paper and live, kept apart
- **Rules** you write in plain English, checked when you plan and close
- **Performance:** win rate, expectancy, a dashboard graph and insights on which
  strategy, time and instrument work for you
- **Second opinions:** send a closed journal to Claude Code or Codex, if you
  connect them, and ask them questions

Position sizes, risk and statistics are calculated by tested Python code, never by an
AI model. Conversations run on [Ollama](https://ollama.com), so they stay on your
machine. Your journals, accounts and chats live in `data/user/` and are never
committed to Git.

## Getting started

Requires Python 3.12 or newer and [Ollama](https://ollama.com).

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
ln -s "$PWD/.venv/bin/aria" ~/.local/bin/aria   # once, to type just `aria`
aria
```

Run it from this folder. The first time, a window asks for your name and your first
account (paper or live, currency, balance, risk per trade and margin cap). After
loading, press any key to open the main page, then talk in plain English:

```text
Thinking of shorting TEST at 20000, stop 20020, target 19950. How many contracts?
Closed it. Got in at 20004 at 09:10, out at 19960 at 09:40, 5 contracts.
Which strategy worked best last month?
```

Everything can also be done with commands, without Ollama: `aria --help`.

## Guides

| | |
|---|---|
| [Planning, closing and currencies](docs/trading.md) | Talking to ARIA, forex, live positions |
| [Accounts](docs/accounts.md) | Paper and live, balances, archive and reset |
| [Rules](docs/rules.md) | Trading rules in plain English |
| [Performance, dashboard and insights](docs/analysis.md) | Statistics and patterns |
| [The app](docs/app.md) | Keys, chats and what stays in this folder |
| [Claude Code and Codex](docs/agents.md) | Reviews and questions |
| [Commands](docs/commands.md) | Every terminal command |
| [Development](docs/development.md) | Setup, tests and code layout |
| [Roadmap](docs/PHASES.md) | What is built and what is next |

## License

[MIT](LICENSE)
