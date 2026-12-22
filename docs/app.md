# The app

The header shows Ollama status and UTC time. On wide terminals, your trading overview
is on the left, the conversation is in the middle, and your chats are on the right.
On compact terminals, `Ctrl+B` cycles through the conversation, chats and trading overview.

Keep a separate chat for each subject, such as DAX, USDGBP or Revision. ARIA uses the name
as the subject, and each chat only remembers its own messages. Chats on the same account
share its journals and results. Closing a chat keeps it: select it under "Closed" to
open it again. Chats are saved in `data/user/chats/`.

| Key | Action |
|---|---|
| `Enter` / `Ctrl+J` | Send / add a line |
| `Ctrl+N` | New chat |
| `Ctrl+W` | Close the chat |
| `F2` | Rename the chat |
| `F3` | Accounts: switch, add, edit, review, archive, restore, reset |
| `F4` | Rules: see breaks, add, change, pause, delete |
| `F5` | Dashboard: a graph of your gains |
| `Ctrl+Up` / `Ctrl+Down` | Previous / next chat |
| `Ctrl+B` | Toggle the overview on wide terminals, swap side panels on narrower terminals, or cycle views on compact terminals |
| `Esc` | Cancel ARIA's question |
| `Ctrl+Q` | Quit |

When ARIA starts, the loading screen reads your journals, draws a black hole bent by
its own gravity, and waits for a key or click before opening the main page.

The mouse works too. The theme is in `src/aria/tui/theme.py`, and the animated
braille mascot above the chat list is in `src/aria/tui/braille_mascot.py`. The loading
screen's black hole is in `src/aria/tui/lens_mascot.py`.
For a simple text chat, use `aria chat --plain`.

## Staying in this folder

ARIA only runs inside this folder, and refuses to start anywhere else. Its database and
journals are kept in `data/user/`. The chat model has no way to name a file or folder, and
ARIA only connects to Ollama on this machine. The one exception is [Claude Code and
Codex](agents.md), which you connect yourself and which only ever get a journal when you
say yes.

This limits what ARIA does. It isn't an operating system sandbox.
