# Planning, closing and currencies

Talk normally. The values below are made up.

```text
Add TEST, name Example Future, priced in EUR, multiplier 1, tick size 1, margin 500
Thinking of shorting TEST at 20000, stop 20020, target 19950. How many contracts?
Closed it. Got in at 20004 at 09:10, out at 19960 at 09:40, 5 contracts.
- Waited for confirmation
- Took profit early
I decided not to take it, the spread was too wide
Delete journal 261201-0930
What's my expectancy?
Look at last month. Which strategy worked best, and when?
My account is 10500 now
```

If an instrument isn't saved yet, ARIA keeps your plan and asks only for what is missing.
Send the details as plain words or pasted JSON; extra fields are ignored, and the name is
optional. The plan is sized as soon as the instrument is saved.

**Forex.** Name any pair of ISO 4217 currencies, such as EURUSD or GBP/JPY; nothing has to be
saved. Size is in units of the first currency (100,000 is a lot). Risk and results are in the
account's currency. ARIA asks for an exchange rate only when your currency isn't in the pair.
Leverage is 30:1 for pairs of major currencies and 20:1 for others. Say `spread 1.2` pips, or use
`--spread`, to include it in the risk.

**Live positions.** A plan is only an idea. When you open the position, say `go live
<trade ID>` or run `aria live`. ARIA asks how many contracts you opened, at what price and
when, with the planned values as defaults. One account can't
hold a long and a short live on the same instrument. Plans in either direction are fine.
A live trade can't be deleted or marked not taken: close it.
To close a position, say `close position` or `close <trade ID>` and ARIA asks for the price
and time. If you made a plan live by mistake, say `back to plan <trade ID>` or run `aria back-to-plan`.
ARIA warns when the margin of your live positions plus a new one would pass the account's
margin cap, both when planning and before going live (where Enter then means no).
It won't let a position go live if the balance not already held as margin can't cover it.
If your balance is wrong, update it with F3 first.

The model only talks. Python does all the calculations, refuses figures you did not
state, and asks you to confirm before anything is saved. **A trade isn't saved until you
see a `Journal created` or `Trade closed` line.**

**Closing review.** After your final thoughts, ARIA asks whether you followed the plan, then
for any mistakes, how you felt and the lesson from the trade. Every question can be skipped
with Enter, and the answers are saved in the journal. If you've connected
[Claude Code or Codex](agents.md), ARIA then offers to send the journal for review.

To permanently delete an open journal, copy its trade ID from **Open Plans**
and type `delete journal <trade ID>` in chat. ARIA shows the plan and asks
you to confirm. Only open plans can be deleted.

Use another model with `aria chat --model NAME` or the `ARIA_MODEL` environment
variable.

## Currencies

Each account has a home currency, and its journals and earnings are in that
currency. Margin is entered in your home currency too. ARIA never looks up exchange
rates: if a rate is missing or more than 12 hours old, it asks you for the current one.

Accounts can have different home currencies and their own risk per trade. An instrument's
margin is saved once; for an account in another currency ARIA converts it, asking for that
rate if needed. To change one account's risk: `aria setup --account NAME --risk-percent 10`.
