# Commands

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
.venv/bin/aria agents                     # or: connect, disconnect NAME, forget NAME
.venv/bin/aria review                     # the latest closed trade, or give a trade ID
.venv/bin/aria ask coach why do I exit early?
```

With several accounts, add `--account NAME`, such as `--account live-us`. `aria stats`
without it reports each account separately.

`aria plan` creates `data/user/YYMMDD-HHMM-{instrument}.json`, using UTC time. A second
plan in the same minute gets an ID ending `.2`. Add
`--no-journal` to only calculate, or `--notes` to also enter your analysis.
`aria close` asks for the prices, times, P&L and your final thoughts. `aria skip` marks a
plan you decided not to take, so it stays out of your results.
