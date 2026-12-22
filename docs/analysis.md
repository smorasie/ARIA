# Performance, dashboard and insights

## Performance

Results are calculated by Python from closed journals, in your home currency. Expectancy is
your average net result per trade. Expectancy in R divides each result by the planned risk,
so it only covers trades with a planned stop.

ARIA won't name a best strategy and time until a group has at least 5 trades, and it warns
you when the overall sample is under 30 trades.

## Dashboard

`F5`, `/dashboard` or "show my dashboard" opens one account's gains as a graph, with a
summary: win rate, profit factor, average win and loss, R, the biggest fall and broken rules.
Each period starts from zero and never earlier than the account's first trade.

| Key | Action |
|---|---|
| `1` to `6` | Last 7 days, 2 weeks, 1 month, 3 months, 6 months, 1 year |
| `0` | All, from the first trade (shown first) |
| `/` | Type any period |
| `a` | Next account. No chat's account changes |
| `←` `→` or the mouse | Pick out a trade on the graph |
| `t` | The trades as a list |
| `Esc` | Back |

A typed period can be a length (`10 days`, `6w`, `3 months`), dates (`since 1 Dec`,
`1 to 14 Dec`, `14/12`), or a name (`today`, `this week`, `last month`, `November`,
`this year`, `all`). Reports in chat understand periods too, as in "how did I do in the last 2 weeks".
A date without a year is the most recent one, and numbers put the day first.

- "last week" is the last 7 days and "last month" is the calendar month before this one.
- A trade counts on the day it opened, as in reports, and is drawn when it closed. Trades
  without times are placed by trade ID, and ARIA says how many.
- The balance line is the account's now, whatever the period. If its change since the start
  differs from the journals' total, ARIA says by how much.

In a terminal, `aria dashboard` asks for the period, or takes one:
`aria dashboard last 2 weeks --account live-us`.

## Insights across accounts

Ask in your own words in any chat, type `/insights`, or run `aria insights`.

| Ask | Or type |
|---|---|
| Which account is doing best? | `/insights accounts` |
| What is my winning strategy so far? | `/insights strategy` |
| What time of day do I trade best? | `/insights time` |
| Which instrument works for me? | `/insights instrument` |
| How long are my positions open? | `/insights holding` |
| Find simple winning correlations | `/insights patterns` |
| What costs me most? | `/insights habits` |
| Everything | `/insights full` |

Any period works: "best strategy in the last 2 weeks", `/insights time since 1 Dec`.
Name an account ("winning strategy in TWR"), or say live or paper, to look at only that.

How ARIA decides, always in Python:

- **Best account:** ranked by R, the result against the money risked, as money favours the
  biggest account. An account needs 5 trades. Return is each result against the balance it
  was traded on, compounded, so deposits and withdrawals don't count.
- **Paper and live** are compared, never put in one group.
- **Luck:** a pattern needs luck to explain it less than 5% of the time, counting
  everything checked. Results are only shuffled within an account, so a good account can't
  make its hour or strategy look good. It needs 15 trades on each side to "hold up".
- **Traps are named:** groups that are negative only because losses went past the risk
  limit, and groups that are the same trades, so they can't be told apart.
- **Long strategy names:** say "group my strategies". ARIA suggests a short list and saves
  only what you approve, in `data/user/settings/`. Journals and rules keep the exact names.
  "show strategy groups" and "clear strategy groups" do what they say.
