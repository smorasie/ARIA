# ARIA project phases

- **Finished:** Phase 0 — Foundation
- **Current:** Phase 2 — Trade journal
- **Next task:** 2.3 — Mark a plan as not taken

Status key: ✅ done · 👉 next · ⬜ not started

## How ARIA is used

1. **Plan:** the user asks ARIA for a position size. ARIA calculates it and creates
   a journal file, `data/user/YYMMDD-HHMM-{instrument}.json`.
2. **Second opinion (Phase 5):** ARIA asks whether to share the file with Claude
   Code, Codex or both. Their notes are added to the journal.
3. **Decide:** the user reviews the file and decides whether to open the position.
4. **Close:** the user gives ARIA the closing information: times, opening and closing
   prices, and final thoughts as bullet points. ARIA records it in the same file.
5. **Polish (Phase 5):** ARIA asks whether to send the closing notes to AI to polish.

## Project rules

These apply to every phase.

1. **ARIA never trades.** It does not place, change or cancel orders.
2. **No broker connection at this stage.** Trade details are entered by the user.
   If this ever changes, the connection would be read-only.
3. **Python does the maths.** Position sizes, risk and statistics come from
   deterministic, tested code. AI interprets those results and does not
   calculate them.
4. **ARIA is local first.** Personal data stays on this machine and out of this
   public repository. Data is only sent to an AI tool when the user chooses to.
5. **ARIA runs in the terminal.**

## ✅ Phase 0 — Foundation

| | Task |
|---|---|
| ✅ | 0.1 Repository and local development setup |
| ✅ | 0.2 SQLite database with versioned migrations |
| ✅ | 0.3 Separate demo and personal modes |
| ✅ | 0.4 Account profile: create, update, confirm, delete |
| ✅ | 0.5 Tidy-up: `.gitignore`, README and this roadmap |

## Phase 1 — Trade planning in the terminal

**Goal:** enter a trade and get the number of contracts to buy, with the risk.
The core is done. The remaining tasks can wait until they are needed.

| | Task |
|---|---|
| ✅ | 1.1 Position calculator for futures and forex |
| ✅ | 1.2 Instrument management: `aria instrument` |
| ✅ | 1.3 Position sizing from the terminal: `aria plan` |
| ✅ | 1.4 Account setup: `aria setup` |
| ⬜ | 1.5 Reminder to reconfirm account values |
| ⬜ | 1.6 Forex in the terminal and journal, including spread and commission |

## 👉 Phase 2 — Trade journal

**Goal:** every trade is stored with enough detail to analyse it later. JSON files
in `data/user/` are the journal; the database holds the account and instruments.

| | Task |
|---|---|
| ✅ | 2.1 Create a journal file when a position is sized |
| ✅ | 2.2 Record closing information: `aria close` |
| 👉 | 2.3 Mark a plan as not taken, so it is left out of results |
| ⬜ | 2.4 Bring in older journals, and read entry and exit times from their notes |
| ⬜ | 2.5 Check journals for missing or inconsistent data |

## ⬜ Phase 3 — Performance analysis

**Goal:** answer questions about performance from journal data, using Python only.

| | Task |
|---|---|
| ⬜ | 3.1 Core statistics: win rate, average win and loss, and expectancy |
| ⬜ | 3.2 Breakdowns by strategy, instrument, session and time of day |
| ⬜ | 3.3 Period reports, such as "which strategy worked best last month, and when" |
| ⬜ | 3.4 Clear handling of trades with no planned stop, which have no R value |
| ⬜ | 3.5 Warnings when a sample is too small to draw a conclusion from |

## ⬜ Phase 4 — Terminal experience

**Goal:** ARIA looks good and is pleasant to use every day. The design is still
to be discussed.

| | Task |
|---|---|
| ⬜ | 4.1 Agree the look and how commands work |
| ⬜ | 4.2 Build the interface over the features from Phases 1–3 |

## ⬜ Phase 5 — AI analysis with Claude Code and Codex

**Goal:** get a second opinion on plans, polish closing notes, and run deeper analysis.

| | Task |
|---|---|
| ⬜ | 5.1 Decide how ARIA connects to them |
| ⬜ | 5.2 After planning: ask whether to use Claude Code, Codex or both, and save their notes in the journal |
| ⬜ | 5.3 After closing: ask whether to send notes to AI, and keep the originals alongside the polished version |
| ⬜ | 5.4 Show exactly what will be sent before sending it |
| ⬜ | 5.5 Send journal data and calculated statistics for deeper analysis |
