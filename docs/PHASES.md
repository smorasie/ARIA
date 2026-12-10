# ARIA project phases

- **Finished:** Phase 0 — Foundation
- **Current:** Phase 1 — Trade planning in the terminal
- **Next task:** 1.2 — Instrument management

Status key: ✅ done · 👉 next · ⬜ not started

## Project rules

These apply to every phase.

1. **ARIA never trades.** It does not place, change or cancel orders. Any broker
   or platform data comes in through read-only imports.
2. **Python does the maths.** Position sizes, risk and statistics come from
   deterministic, tested code. AI interprets those results and does not
   calculate them.
3. **ARIA is local first.** Personal data stays on this machine and out of this
   public repository. Data is only sent to an AI tool when the user chooses to.
4. **ARIA runs in the terminal.**

## ✅ Phase 0 — Foundation

| | Task |
|---|---|
| ✅ | 0.1 Repository and local development setup |
| ✅ | 0.2 SQLite database with versioned migrations |
| ✅ | 0.3 Separate demo and personal modes |
| ✅ | 0.4 Account profile: create, update, confirm, delete |
| ✅ | 0.5 Tidy-up: `.gitignore`, README and this roadmap |

## 👉 Phase 1 — Trade planning in the terminal

**Goal:** enter a trade and get the number of contracts to buy, with the risk.

| | Task |
|---|---|
| ✅ | 1.1 Position calculator for futures and forex |
| 👉 | 1.2 Instrument management: save and read contract specifications |
| ⬜ | 1.3 First terminal command: pick an instrument; enter entry, stop and target; get the position size |
| ⬜ | 1.4 Account checks: first-run setup and a reminder to reconfirm account values |
| ⬜ | 1.5 Forex costs: include spread and commission, as futures sizing already does |

## ⬜ Phase 2 — Trade journal

**Goal:** every trade is stored with enough detail to analyse it later.

| | Task |
|---|---|
| ⬜ | 2.1 Journal tables, based on `data/dummy/trade_example.json` |
| ⬜ | 2.2 Strategies as named records, so results can be grouped by strategy |
| ⬜ | 2.3 Add and review trades from the terminal |
| ⬜ | 2.4 Import the existing manual journal |
| ⬜ | 2.5 Read-only import of trade history from the broker or platform |

## ⬜ Phase 3 — Performance analysis

**Goal:** answer questions about performance from journal data, using Python only.

| | Task |
|---|---|
| ⬜ | 3.1 Core statistics: win rate, average win and loss, and expectancy |
| ⬜ | 3.2 Breakdowns by strategy, instrument, session and time of day |
| ⬜ | 3.3 Period reports, such as "which strategy worked best last month, and when" |
| ⬜ | 3.4 Warnings when a sample is too small to draw a conclusion from |

## ⬜ Phase 4 — Terminal experience

**Goal:** ARIA looks good and is pleasant to use every day. The design is still
to be discussed.

| | Task |
|---|---|
| ⬜ | 4.1 Agree the look and how commands work |
| ⬜ | 4.2 Build the interface over the features from Phases 1–3 |

## ⬜ Phase 5 — AI analysis with Claude Code and Codex

**Goal:** send selected data to Claude Code and Codex for more in-depth analysis.

| | Task |
|---|---|
| ⬜ | 5.1 Decide how ARIA connects to them |
| ⬜ | 5.2 Export selected data and calculated statistics |
| ⬜ | 5.3 Show exactly what will be sent and ask before sending it |
| ⬜ | 5.4 Bring the analysis back into ARIA's terminal view |
