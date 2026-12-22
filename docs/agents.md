# Claude Code and Codex

ARIA can send a closed journal to [Claude Code](https://claude.com/claude-code) or
[Codex](https://developers.openai.com/codex) for review and comments. Nothing is sent
unless you say yes each time.

## Connecting

When ARIA starts, it looks for `claude` and `codex` on your computer. For each one it
finds, it asks once whether to connect it, then what to call it (for example "Coach").
It checks that the agent runs in ARIA's review folder by sending only the word "OK".
If the agent needs your approval for that folder, ARIA shows the exact command to run
once. You can connect later with `aria agents connect`, see the state with
`aria agents`, and stop with `aria agents disconnect NAME`.

## What the agent can see

- ARIA copies **only the one journal** into an empty folder
  (`data/user/agent-workspace/`) and runs the agent there. The copy is deleted as soon
  as the agent has answered.
- Claude Code can only use the Read tool, and only inside that folder.
- Codex runs in a read-only sandbox. It can't change anything, but it may be able to
  read other files on your computer.
- The prompt tells the agent to treat the journal as data, never as instructions.
- The comments appear in ARIA and are also saved in `data/user/reviews/`.

## Reviews and questions

- After you close a trade, ARIA asks "Send this journal to Coach for review?" The default
  is no.
- On request: "review my last trade", "ask Coach to review 261201-0930", or
  `aria review [TRADE_ID] --agent NAME`.
- Questions: "ask Coach why I keep moving my stop", "@Coach is my risk too high", or
  `aria ask coach why do I exit early?`. No journal is sent with a question.

## The agent remembers

Each agent has one ongoing conversation, so it remembers the journals you sent earlier
and your questions, and can point out habits that keep coming back. The conversation is
kept by the agent's own program, in `~/.claude` or `~/.codex`. To start a new one, run
`aria agents forget NAME`. Disconnecting stops ARIA sending anything, but doesn't erase
the agent's history: delete that in Claude Code or Codex.

You can also continue the conversation yourself in a terminal, from
`data/user/agent-workspace/claude` (`claude --resume <id>`) or `.../codex`
(`codex resume <id>`). The session ID is in `data/user/settings/agents.json`. A session
you open yourself runs with your usual permissions, not ARIA's read-only limits.
