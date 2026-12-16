# ARIA project phases

- **Finished:** Phase 0 — Foundation
- **Current:** Phase 4 — Conversation and terminal experience
- **Next task:** none planned
- **Not planned:** 1.8 Forex in the terminal and journal, and further design work on the app

## Open questions

- **Commission:** how fees should be handled is still to be decided. For now each
  instrument keeps its saved value.

Status key: ✅ done · 👉 next · ⬜ not started · ⏸ not planned

## How ARIA is used

The user talks to ARIA in plain English, through a local Ollama model.

1. **Plan:** the user asks ARIA for a position size. ARIA calculates it and creates
   a journal file, `data/user/YYMMDD-HHMM-{instrument}.json`, in the home currency.
   If an exchange rate is missing or over 12 hours old, ARIA asks for it.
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
4. **ARIA stays in its folder.** It only runs inside the project, keeps its data in
   `data/user/`, and only connects to Ollama on this machine.
5. **The model only talks.** It can't invent figures: Python refuses numbers the user
   did not state, asks for exchange rates directly, prints results itself and asks
   before saving anything.
6. **ARIA is local first.** Personal data stays on this machine and out of this
   public repository. Ollama runs locally. Data is only sent to an outside AI tool
   when the user chooses to.
7. **ARIA runs in the terminal.**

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
| ✅ | 1.4 Account setup and home currency: `aria setup` |
| ✅ | 1.5 Exchange rates entered by the user, asked for again after 12 hours: `aria rate` |
| ✅ | 1.6 Margin saved in the home currency |
| ✅ | 1.7 First-run setup, remembered details and a weekly account size reminder |
| ⏸ | 1.8 Forex in the terminal and journal, asking for each currency's rate to the home currency, with earnings in the home currency |
| ✅ | 1.9 Several paper and live accounts, with journals and chats assigned to one |
| ⬜ | 1.10 Balance history: deposits, withdrawals and resets |
| ✅ | 1.11 Archive, restore and reset accounts |
| ✅ | 1.12 Start balance, and what each account earned or lost since |
| ✅ | 1.13 Update the balance when a trade closes, after confirmation |

## Phase 2 — Trade journal

**Goal:** every trade is stored with enough detail to analyse it later. JSON files
in `data/user/` are the journal; the database holds the account and instruments.

| | Task |
|---|---|
| ✅ | 2.1 Create a journal file when a position is sized |
| ✅ | 2.2 Record closing information: `aria close` |
| ✅ | 2.3 Mark a plan as not taken, so it is left out of results: `aria skip` |
| ✅ | 2.4 Add opening time, closing time and notes headers to the current journals |
| ⬜ | 2.5 Check journals for missing or inconsistent data |

## Phase 3 — Performance analysis

**Goal:** answer questions about performance from journal data, using Python only.

| | Task |
|---|---|
| ✅ | 3.1 Core statistics: win rate, average win and loss, and expectancy |
| ✅ | 3.2 Breakdowns by strategy, instrument and time of day: `aria stats` |
| ✅ | 3.3 Period reports, such as "which strategy worked best last month, and when" |
| ✅ | 3.4 Answer these questions in the chat |
| ✅ | 3.5 Clear handling of trades with no planned stop, which have no R value |
| ✅ | 3.6 Warnings when a sample is too small to draw a conclusion from |
| ✅ | 3.7 Trading rules: warnings when planning and closing, and breaks found in past trades |
| ✅ | 3.8 Dashboard for each account: a graph of gains and a simple summary |
| ✅ | 3.9 Insights across accounts: best account, strategy and simple patterns |

## Phase 4 — Conversation and terminal experience

**Goal:** the user talks to ARIA naturally, and it looks good. The first version of the
app is built. No further design work is planned.

| | Task |
|---|---|
| ✅ | 4.1 Plain-English chat through Ollama: run `aria` |
| ✅ | 4.2 Choose the best Ollama model for conversation: `qwen3:8b` for now, may be upgraded later |
| ✅ | 4.3 First look: black with red accents, and the logo from the concept art |
| ✅ | 4.4 First version of the app: setup window, account and results panel, and separate chats |
| ⬜ | 4.5 Polish closing notes with the local model, keeping the originals |

## ⬜ Phase 5 — AI analysis with Claude Code and Codex

**Goal:** get a second opinion on plans, polish closing notes, and run deeper analysis.

| | Task |
|---|---|
| ⬜ | 5.1 Decide how ARIA connects to them |
| ⬜ | 5.2 After planning: ask whether to use Claude Code, Codex or both, and save their notes in the journal |
| ⬜ | 5.3 After closing: ask whether to send notes to AI, and keep the originals alongside the polished version |
| ⬜ | 5.4 Show exactly what will be sent before sending it |
| ⬜ | 5.5 Send journal data and calculated statistics for deeper analysis |
