# Trading rules

You create rules in English, from a menu (`F4`, or `/rules`) or with `aria rules`.

```text
add a rule: max 3 trades a day for all accounts
keep me to my risk limit
show my rules
change rule 2 to risk no more than 1% per trade
pause rule 2
resume rule 2
delete rule 2
```

| Rule | Say |
|---|---|
| Trades per day or week | max 3 trades a day |
| Losses per day, or in a row | stop after 2 losses in a row |
| Break after a loss | wait 15 minutes after a loss |
| Loss per day or week | max daily loss 2% |
| Risk per trade | stay within my risk limit |
| Loss on one trade | no loss bigger than my risk limit |
| Margin | stay within my margin cap |
| Contracts | max 5 contracts |
| Size against the plan | stick to planned size |
| Stop | always use a stop |
| Reward to risk | minimum 2R |
| Strategies | only use strategies Pullback, Breakthrough |
| Instruments | only trade instruments MES, FDX |
| Hours (UTC) and days | only trade between 14:30 and 16:30, no trading on Fridays |
| Time in a trade | hold no longer than 30 minutes |
| Anything else | your own words: ARIA asks you yes or no |

End a rule with "on MES" or a strategy ARIA knows, such as "for Scalping", to limit it.
A rule covers one account, every live account, every paper account or all of them.
Before saving, ARIA shows what it understood and how many past trades it would flag.

- **Planning:** ARIA warns, or asks first with Enter meaning no, as you chose for that rule.
  Today's other open plans count as trades. A what-if only warns.
- **Closing:** the trade is always saved, then ARIA says what it broke.
- **Past trades:** the report and the Rules panel flag breaks, and trade lists mark them.
  An asterisk means it happened before you set the rule. History is judged by today's rules.

Percentages and "my risk limit" use the balance and limit saved in each trade's journal.
Risk includes a fill further from the stop than planned. Weeks start on Monday, and days
and times are UTC. If a journal lacks what a rule needs, ARIA says it can't check instead
of guessing. Strategy names must match your list, ignoring case and punctuation. Rules
only see what you record, and ARIA can't stop a trade at your broker.
