"""Plain-English chat with ARIA through a local Ollama model."""

import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from time import monotonic
from typing import Literal

from aria import account_repository as accounts
from aria import account_scope, agents, closing, console, dashboard, insight_questions, insight_report, periods
from aria import instrument_text
from aria import journal as journals
from aria import positions
from aria import prompts, rule_book, rule_text
from aria.tools import TOOL_SCHEMAS, ToolRunner

# Only ever the Ollama service on this machine, so conversations stay local.
OLLAMA_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen3:8b"
MAX_TOOL_ROUNDS = 6
# Older messages stay in the chat but are not sent, so long chats still fit the model.
MAX_CONTEXT_MESSAGES = 24
REQUEST_TIMEOUT_SECONDS = 300
Activity = Literal["thinking", "token", "error", "success"]

SYSTEM_PROMPT = """You are ARIA, a friendly trading journal and analysis assistant. \
You talk with the user in plain, natural English, like a colleague. Keep replies short.

Rules:
- You never trade. You cannot place, change or cancel orders, and you never tell the \
user to open or close a position. The decision is always theirs.
- You never do trading calculations yourself. Use the tools. Python does the maths.
- Use a tool when the user wants to size a position, set up their account, save an \
instrument, record a closed trade, or look at a journal.
- Never guess a price, time, amount or size. If something is missing, ask only for \
what is missing, in plain English. Ignore extra details a tool doesn't take; never \
ask the user to send a message again without them.
- Never ask for exchange rates. The tools ask the user directly when one is needed.
- When a tool result says shown_to_user, the user has already seen the figures. Do not \
repeat or recalculate them; add a brief comment at most.
- If a tool returns an error, explain it simply or ask for what is needed.
- Never work out statistics yourself. Use show_performance.
- Never state live positions or open plans from memory. Use get_status.
- For past or closed trades, use list_trades, then get_journal for one trade's \
details. get_status only lists plans that are still waiting to be closed.
- If a journal field is empty or null, say it was not recorded. Never fill the gap.
- Never judge how well the user is doing, or which account, strategy, time or instrument is best. Say to type /insights for that.
- For general conversation, just reply normally. Do not use a tool.
- Each chat works on one account, named below. You cannot change it or act on another \
account. Never guess whether an account is paper or live: it is stated below.
- The app saves and checks trading rules itself, and you can't. If asked, say to type "add a rule" or "show my rules".

Using tools:
- Read the whole message carefully. If it already contains the details a tool needs, \
use the tool straight away. Never ask for something the user has already told you.
- To use a tool, reply with only this JSON and no other words: \
{{"name": "tool_name", "arguments": {{...}}}}
- "shorting" or "long" describes the direction; the tool works it out from the prices.
- Never ask for the contract multiplier or tick size when planning a trade.
- A currency pair such as EURUSD needs nothing saved: call plan_trade with it. Never \
ask for its multiplier, tick size or margin.
- Python shows the user the details and asks them to confirm before anything is saved. \
So never read details back, never ask "is this correct?", and never say something is \
saved or recorded unless a tool result says so.
- When the user says they closed a trade and gives prices, times and contracts, use \
close_trade immediately, with any bullet points they wrote as notes, word for word.

Examples:
User: my account is 5000 GBP and I risk 2 percent
You: {{"name": "setup_account", "arguments": {{"account_size": 5000, "risk_percent": 2, \
"home_currency": "GBP"}}}}
User: add ABC, name Example Future, priced in USD, multiplier 5, tick 0.25, margin 900
You: {{"name": "save_instrument", "arguments": {{"symbol": "ABC", "name": "Example \
Future", "quote_currency": "USD", "contract_multiplier": 5, "tick_size": 0.25, \
"margin": 900}}}}
User: thinking of going short ABC at 100, stop 110, target 70. how many contracts?
You: {{"name": "plan_trade", "arguments": {{"symbol": "ABC", "entry": 100, "stop": 110, \
"target": 70}}}}
User: what if I bought ABC at 100 with a stop at 90 and target 130, no journal
You: {{"name": "plan_trade", "arguments": {{"symbol": "ABC", "entry": 100, "stop": 90, \
"target": 130, "what_if": true}}}}
User: closed it. in at 101 at 09:15, out at 95 at 09:50, 2 contracts. \
- stayed patient - exited late
You: {{"name": "close_trade", "arguments": {{"opening_price": 101, "closing_price": 95, \
"contracts": 2, "opening_time": "09:15", "closing_time": "09:50", "notes": ["stayed \
patient", "exited late"]}}}}
These examples are only to show the format. Use the user's real details.

{profile}

The current UTC time is {now}."""


def _system_prompt(topic: str | None = None, account: dict | None = None) -> str:
    profile = "No account is chosen for this chat."
    if account is not None:
        others = [
            accounts.display_name(other)
            for other in accounts.list_accounts()
            if other["account_key"] != account["account_key"]
        ]
        name = account.get("user_name") or "not given"
        profile = (
            f"This chat's account is {accounts.display_name(account)}, a {account['kind']} "
            f"account. Other accounts, not used in this chat: {', '.join(others) or 'none'}. "
            "You already know this about the user, so never ask for it again unless they "
            f"want to change it. The user's name: {name} (your own name is ARIA). "
            f"Their home currency: {account['account_currency']}. "
            f"Their account size: {account['account_size']}. "
            f"Start balance: {account['start_balance'] or 'not set'}; "
            f"since then: {accounts.change_text(account)}. "
            f"Their risk per trade: {account['risk_fraction'] * 100:g}%. "
            f"Their margin cap: {account['max_margin_fraction'] * 100:g}%. "
            "If they say any of these changed, use setup_account."
        )
    if topic:
        profile += (
            f' The user named this chat "{topic}", so assume that is the subject unless '
            "they say otherwise."
        )
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    return SYSTEM_PROMPT.format(now=now, profile=profile)



DECISION_REPLY = (
    "That decision is yours. I don't have live market data, so any opinion from me "
    "wouldn't mean much. I can size a position or look through your journal if that "
    "helps. A second opinion on your plans is coming in a later stage."
)

_DECISION_PATTERN = re.compile(
    r"\b(should|shall) i\b.*\b(go|buy|sell|short|long|enter|open|close|exit|take|get)\b"
    r"|\bi should (go|buy|sell|short|long|enter|open|close|exit|take|get)\b"
    r"|\b(is|would) (it|this|that) (be )?(a )?(good|safe|smart|right)\b.*\b"
    r"(buy|sell|short|long|enter|trade|entry)\b",
    re.IGNORECASE | re.DOTALL,
)
_CLOSE_PATTERN = re.compile(
    r"\b(closed|exited|got out|out at|stopped out|took profit)\b", re.IGNORECASE
)
_TIME_PATTERN = re.compile(r"\b\d{1,2}:\d{2}\b")
_BULLET_PATTERN = re.compile(r"^\s*[-*•]\s+(.+?)\s*$", re.MULTILINE)

_CLOSE_FIELDS = {
    "type": "object",
    "properties": {
        "trade_id": {"type": ["string", "null"]},
        "opening_price": {"type": "number"},
        "closing_price": {"type": "number"},
        "contracts": {"type": "integer"},
        "opening_time": {"type": "string"},
        "closing_time": {"type": "string"},
        "realised_pnl": {"type": ["number", "null"]},
    },
    "required": [
        "opening_price",
        "closing_price",
        "contracts",
        "opening_time",
        "closing_time",
    ],
}
_CLOSE_INSTRUCTIONS = (
    "Extract the closed trade's details from the user's message as JSON. Use only what "
    "the message says. opening_price is where they got in and closing_price is where "
    "they got out. Times are HH:MM. Use null for trade_id and realised_pnl unless stated."
)


_QUESTION_START = re.compile(
    r"^\s*(what|how|why|when|where|which|who|if|could|would|should|can|do|does|did|is|are)\b",
    re.IGNORECASE,
)
_SIZE_UPDATE = re.compile(
    r"\b(?:account|balance)(?: size| balance)?"
    r"(?: is| now| has| gone| went| grown| dropped| fallen| changed| to| at| =|:)+\s*"
    r"[£$€]?(\d[\d,]*(?:\.\d+)?)(?![\d.,]*\s*[kK%])",
    re.IGNORECASE,
)
_START_WORDS = re.compile(
    r"\b(?:start(?:ing)?|opening|initial) (?:account )?(?:balance|size|capital)\b"
    r"|\b(?:account|balance) (?:started|began)\b",
    re.IGNORECASE,
)
_START_UPDATE = re.compile(
    r"(?:\b(?:start(?:ing)?|opening|initial) (?:account )?(?:balance|size|capital)"
    r"|\b(?:account|balance) (?:started|began))"
    r"(?: is| was| now| at| with| of| to| =|:| =)*\s*"
    r"[£$€]?(\d[\d,]*(?:\.\d+)?)(?![\d.,]*\s*[kK%])",
    re.IGNORECASE,
)
_MOVED_MONEY_UPDATE = re.compile(
    r"\b(?:withdr[ae]w\w*|deposit\w*|took out|paid in|topped up|cashed out)\b.*?"
    r"\b(?:sitting at|now at|left with|down to|up to|back to|leaves me with|i have)\s*"
    r"[£$€]?(\d[\d,]*(?:\.\d+)?)(?![\d.,]*\s*[kK%])",
    re.IGNORECASE | re.DOTALL,
)
_RISK_UPDATE = re.compile(
    r"\b(?:risk|risking)(?: per trade| is| now| to| at| =|:)*\s*"
    r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)",
    re.IGNORECASE,
)
_CURRENCY_UPDATE = re.compile(
    r"\b(?:home|account) currency(?: is| now| to| =|:)+\s*([A-Za-z]{3})\b", re.IGNORECASE
)
_NAME_UPDATE = re.compile(r"\b(?:my name is|call me)\s+([^\W\d_][\w'-]*)", re.IGNORECASE)


def saved_details_update(text: str) -> dict:
    """Return the saved details a statement changes, or nothing for a question.

    Python recognises these itself because a model can claim to have saved a new
    value without doing so.
    """
    stripped = text.strip()
    if stripped.endswith("?") or _QUESTION_START.match(stripped):
        return {}
    update = {}
    if _START_WORDS.search(stripped):
        # "Start balance is 5000" must never overwrite the balance the account has now.
        if match := _START_UPDATE.search(stripped):
            update["start_balance"] = match.group(1).replace(",", "")
    elif match := _SIZE_UPDATE.search(stripped) or _MOVED_MONEY_UPDATE.search(stripped):
        update["account_size"] = match.group(1).replace(",", "")
    if match := _RISK_UPDATE.search(stripped):
        update["risk_percent"] = match.group(1)
    if match := _CURRENCY_UPDATE.search(stripped):
        update["home_currency"] = match.group(1)
    if match := _NAME_UPDATE.search(stripped):
        update["user_name"] = match.group(1)
    return update


_NOT_TAKEN_PATTERN = re.compile(
    r"\b(?:didn'?t|did not|won'?t|will not|not going to|decided not to|chose not to) "
    r"(?:take|open|enter|place)\b"
    r"|\bnot taking (?:it|that|this)\b"
    r"|\b(?:skipped|passed on)\b.*(?:\b(?:trade|plan|it|that|this)\b|\b\d{6}-\d{4}(?:\.\d{1,3})?\b)",
    re.IGNORECASE | re.DOTALL,
)
_REPORT_PATTERN = re.compile(
    r"\b(?:expectancy|win ?rate|performance|stats|statistics|how did i do"
    r"|how(?: am i| i'?m| i’m| i am|'?s i| do you think i'?m) doing|(?:brief|quick|short) analysis"
    r"|how have i (?:done|been doing)|best strategy|works? best|best time|worked best)\b"
    r"|\bwhat(?:'s| is| was)\b.*\b(?:p&l|pnl|profit)\b"
    r"|\banaly[sz](?:e|ing|r|er|is)\b[^.!?\n]*\b(?:trades|results|account)\b"
    r"|\b(?:full|complete) analysis\b"
    r"|\bhow many (?:closed |losing |winning )?trades\b",
    re.IGNORECASE | re.DOTALL,
)
_TRADE_ID_PATTERN = re.compile(rf"\b{journals.TRADE_ID}\b")
_DELETE_JOURNAL_COMMAND = re.compile(
    r"(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:delete|remove)\s+"
    r"(?:(?:the|my|this)\s+)?(?:(?:open|planned)\s+)?(?:journal|plan)"
    rf"(?:\s+({journals.TRADE_ID}))?(?:\s+please)?[.!?]?",
    re.IGNORECASE,
)
_DONE = r"(?:saved|updated|recorded|logged|remembered|stored)"
_OWN_DETAILS = (
    r"(?:account|balance|risk|margin|trade|journal|plan|name|currency|rate|rule|note|notes"
    r"|size|details|profile|settings?|instrument|change|changes|everything|that|this|it)"
)
# The words of a claim that something was saved. Only saying what is saved, as in
# "you have one instrument saved", is not a claim.
_SAVE_CLAIM_PATTERN = re.compile(
    r"\bi(?:'?ve| have)?(?: now| just| successfully| also)*"
    rf" (?:{_DONE}|set|changed|noted|adjusted)\b"
    r"|^\W*(?:(?:all|done|ok|okay|got it|great|perfect|sure|successfully|now|and)[,!:]? )*"
    rf"{_DONE}\b(?!:| (?:instruments?|exchange|rates?|rules?|trades?|results|figures|data)\b)"
    rf"|\b{_OWN_DETAILS}(?: [\w·.-]+){{0,3}}?(?:'s| is| are| was| were| has been| have been)"
    rf"(?: now| all| successfully| been)* {_DONE}\b"
    r"|\b(?:has|have) (?:now |successfully )?been (?:now |successfully )?(?:saved|updated|stored)\b"
    rf"|\b(?:successfully|(?:is|are) now|'s now) {_DONE}\b"
    rf"|\b{_DONE} (?:successfully\b|for you\b|it\b|that for\b|your (?:account|balance|risk|trade)\b)"
    r"|\byour new (?:account|balance|risk|size|home|name)\b"
    r"|\byour (?:account|balance|risk|home|name)\b[^!?\n]*?\bis now\b",
    re.IGNORECASE,
)
_NOT_A_CLAIM = re.compile(
    r"\b(?:no|not|never|nothing|none|if|once|unless|whether|until|will be)\b|n't\b"
    r"|^\W*(?:would|should|shall|do|did|does|can|could|is|are|was|has|have|which|what)\b",
    re.IGNORECASE,
)
CHOOSE_ACCOUNT = (
    "This chat has no account yet, so I haven't done anything. Choose one with F3 in the "
    "app, or start with: aria chat --plain --account NAME"
)
NOT_SAVED_NOTE = (
    "(Please note: nothing was saved just now. To change your account size, you can say "
    "something like \"my account is 8500 now\".)"
)
_CHANGE_CLAIM_PATTERN = re.compile(
    r"\b(?:i'?ve|i have|i|successfully|has been|have been|been) "
    r"(?:reset|removed|deleted|erased|archived|restored|cleared|wiped)\b",
    re.IGNORECASE,
)
_RULE_CLAIM_PATTERN = re.compile(
    r"\bi(?:'ll| will) (?:warn|alert|remind|stop|limit|restrict) you\b"
    r"|\bi(?:'ll| will) (?:keep (?:track|an eye|watch|you (?:to|at|under|within))|monitor|watch"
    r"|make sure you|keep (?:that|this) in mind|be (?:as )?strict)\b"
    r"|\brule (?:is|has been|was) (?:now )?(?:added|set|created|saved|active|in place)\b"
    r"|\bi(?:'ve| have) (?:added|created|set(?: up)?) (?:a |the |that |your |this )?(?:new )?rule\b",
    re.IGNORECASE,
)
NO_RULE_NOTE = (
    "(Please note: no rule was saved just now. To make one, type something like "
    '"add a rule: max 3 trades a day".)'
)
UNKNOWN_ACTION = (
    "I can't do that from chat, so nothing was done. For trading rules, type "
    '"add a rule" or "show my rules".'
)
NOT_CHANGED_NOTE = (
    "(Please note: nothing was changed just now. I can't reset, remove or erase anything "
    "by saying so.)"
)
_GO_LIVE_COMMAND = re.compile(
    rf"(?:please )?(?:go live|(?:move|make|set|put)(?: (?:the|my|this))?(?: plan| trade)?"
    rf"(?: (?P<first>{journals.TRADE_ID}))?(?: to)? live)"
    rf"(?: (?:on |with )?(?:plan |trade )?(?P<second>{journals.TRADE_ID}))?"
    rf"(?: at (?P<time>\d{{1,2}}:\d{{2}}))?[.!]?",
    re.IGNORECASE,
)
_BACK_TO_PLAN_COMMAND = re.compile(
    rf"(?:please )?(?:(?:move|put|set|send)(?: (?:the|my|this))?(?: position| trade)?"
    rf"(?: (?P<first>{journals.TRADE_ID}))? )?back to (?:a )?plans?"
    rf"(?: (?P<second>{journals.TRADE_ID}))?[.!]?",
    re.IGNORECASE,
)
# A request to close, with no prices in it. "Closed at 6860 at 09:30" is read elsewhere.
_CLOSE_COMMAND = re.compile(
    rf"(?:(?:can|could) (?:we|you|i) |i(?: want| would like|'d like) to |let'?s )?(?:please )?"
    rf"close(?: out)?(?: (?:the|my|this|a|that))?(?: (?:live|open))?"
    rf"(?: (?:position|trade|pos))?(?: (?P<id>{journals.TRADE_ID}))?"
    rf"(?: (?:(?:on|in) )?(?P<symbol>(?-i:[A-Z][A-Z0-9]{{1,7}})))?(?: (?:position|trade))?"
    rf"(?: now)?(?: please)?[?.!]*",
    re.IGNORECASE,
)
# "review my last trade", "ask Claude to review 261201-0930". Only these exact shapes run a review.
_REVIEW_COMMAND = re.compile(
    rf"(?:please )?(?:(?:ask|have|get) (?P<agent1>[\w-]+) to )?review"
    rf"(?: (?:the|my|this|that|last|latest|most recent))*"
    rf"(?: (?P<what>trade|journal))?(?: (?P<id>{journals.TRADE_ID}))?"
    rf"(?: (?:with|by|using) (?P<agent2>[\w-]+))?[?.!]*",
    re.IGNORECASE,
)
_SLASH_COMMAND = re.compile(r"/[a-z]+(?:\s.*)?", re.IGNORECASE)
ACCOUNT_COMMANDS = ("/accounts", "/archive", "/restore", "/reset")
ADMIN_REPLY = (
    "I can't do that from chat, so nothing was changed. You can do it yourself: press F3, "
    "or type /archive, /restore or /reset on its own in the app. In a terminal use: "
    "aria account archive, restore, restore-journals or reset."
)
UNKNOWN_COMMAND = "I don't know that command, so nothing was changed."
_UNKNOWN_CALL = re.compile(r'(?:```(?:json)?\s*)?\{\s*"name"\s*:.*\}(?:\s*```)?', re.DOTALL)
_SAVED_RESULT_KEYS = ("saved", "journal", "outcome", "not_taken")


def _tool_saved_something(result_text: str) -> bool:
    try:
        result = json.loads(result_text)
    except ValueError:
        return False
    return isinstance(result, dict) and any(result.get(key) for key in _SAVED_RESULT_KEYS)


def claims_a_save(reply: str) -> bool:
    """Whether a reply says it saved something, rather than saying what is saved."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n", reply.replace("’", "'")):
        for match in _SAVE_CLAIM_PATTERN.finditer(sentence):
            before = sentence[: match.start()]
            start = max(before.rfind(","), before.rfind(";"), before.lower().rfind(" but ")) + 1
            if not _NOT_A_CLAIM.search(sentence[start : match.end()].lstrip()):
                return True
    return False


def is_not_taken_statement(text: str) -> bool:
    """Return whether the user is saying they decided against a trade."""
    stripped = text.strip()
    if stripped.endswith("?") or _QUESTION_START.match(stripped):
        return False
    return bool(_NOT_TAKEN_PATTERN.search(stripped))


def is_report_request(text: str) -> bool:
    """Return whether the user is asking about their performance."""
    return bool(_REPORT_PATTERN.search(text))


def _result_reply(result_text: str) -> str | None:
    """Return Python's reply for sizing and closing results, whose figures are printed.

    The model doesn't comment on these, so it can't misstate a figure or turn a
    calculation into advice such as "you should short".
    """
    try:
        result = json.loads(result_text)
    except ValueError:
        return None
    if isinstance(result, dict) and result.get("ask_user"):
        return result["ask_user"]
    if isinstance(result, dict) and result.get("needs_instrument"):
        return result["needs_instrument"]
    if not isinstance(result, dict) or not result.get("shown_to_user"):
        return None
    if result.get("report"):
        return "Those figures are calculated directly from your journals."
    if "trades" in result:
        if not result["trades"]:
            return "There are no closed trades in your journals yet."
        return (
            f"Those are from your journals: {result['closed_trades']} closed trades in all. "
            "Give me a trade ID if you'd like the details of one."
        )
    if result.get("not_taken"):
        return "OK. That plan won't count in your results."
    if result.get("outcome"):
        return "That's in your journal now."
    if result.get("journal"):
        return f"That's the size for your plan, saved as {result['journal']}. The decision is yours."
    if result.get("declined"):
        return "OK, I didn't create a journal."
    return "That's the calculation. Nothing was saved."


def is_decision_question(text: str) -> bool:
    """Return whether the user is asking ARIA to make a trading decision."""
    return bool(_DECISION_PATTERN.search(text))


def looks_like_closed_trade(text: str) -> bool:
    """Return whether a message reports a closed trade with its times."""
    return bool(_CLOSE_PATTERN.search(text)) and bool(_TIME_PATTERN.search(text))


def bullet_notes(text: str) -> list[str]:
    """Return the user's bullet points exactly as written."""
    return _BULLET_PATTERN.findall(text)


class OllamaError(RuntimeError):
    """Raised when the local Ollama service cannot answer."""


class OllamaClient:
    """Minimal client for Ollama's local chat API."""

    def __init__(self, model: str = DEFAULT_MODEL, url: str = OLLAMA_URL) -> None:
        self.model = model
        self.url = url.rstrip("/")

    def chat(
        self, messages: list[dict], tools: list[dict], response_format: dict | None = None,
        *, on_token: Callable[[], None] | None = None,
    ) -> dict:
        """Send messages; ``response_format`` forces JSON matching a schema."""
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": on_token is not None,
            # Thinking made replies about four times slower with the same tool calls.
            "think": False,
            "options": {"temperature": 0, "num_ctx": 8192},
        }
        if response_format is not None:
            payload["format"] = response_format
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"{self.url}/api/chat",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(
                request, timeout=REQUEST_TIMEOUT_SECONDS
            ) as response:
                if on_token is not None:
                    return self._read_stream(response, on_token)
                return json.loads(response.read().decode("utf-8"))["message"]
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")
            raise OllamaError(f"Ollama returned an error: {detail}") from None
        except (urllib.error.URLError, TimeoutError) as error:
            raise OllamaError(
                f"Could not reach Ollama at {self.url}. Is it running? ({error})"
            ) from None
        except (KeyError, ValueError) as error:
            raise OllamaError(f"Unexpected reply from Ollama: {error}") from None

    def stream_chat(
        self, messages: list[dict], tools: list[dict], *, on_token: Callable[[], None],
        response_format: dict | None = None,
    ) -> dict:
        """Notify the caller on streamed content and return the completed message."""
        return self.chat(messages, tools, response_format, on_token=on_token)

    @staticmethod
    def _read_stream(response, on_token: Callable[[], None]) -> dict:
        content = []
        calls = []
        for line in response:
            if not line.strip():
                continue
            chunk = json.loads(line)
            if error := chunk.get("error"):
                raise OllamaError(f"Ollama returned an error: {error}")
            part = chunk.get("message") or {}
            if token := part.get("content"):
                content.append(token)
                on_token()
            calls.extend(part.get("tool_calls") or [])
            if chunk.get("done"):
                message = {"role": "assistant", "content": "".join(content)}
                if calls:
                    message["tool_calls"] = calls
                return message
        raise OllamaError("Ollama ended the stream before completing its reply.")

    def problem(self) -> str | None:
        """Return why ARIA can't chat right now, or ``None`` if Ollama is ready."""
        try:
            with urllib.request.urlopen(f"{self.url}/api/tags", timeout=3) as response:
                models = json.loads(response.read().decode("utf-8"))["models"]
            names = {model["name"] for model in models}
        except (OSError, KeyError, TypeError, ValueError):
            return "Ollama is not running"
        if self.model in names or f"{self.model}:latest" in names:
            return None
        return f"{self.model} is not installed"


def _tool_names() -> set[str]:
    return {schema["function"]["name"] for schema in TOOL_SCHEMAS}


def extract_tool_calls(message: dict) -> list[dict]:
    """Return requested tool calls as ``{"name", "arguments"}`` dictionaries.

    Some models write the request as JSON in their text instead of using Ollama's
    ``tool_calls`` field, often surrounded by sentences or a code block, so both forms
    are accepted. In text, only JSON naming a real tool counts as a request.
    """
    calls = []
    for call in message.get("tool_calls") or []:
        function = call.get("function", {})
        calls.append(
            {"name": function.get("name"), "arguments": function.get("arguments") or {}}
        )
    if calls:
        return calls
    return _tool_calls_in_text(message.get("content") or "")


def _tool_calls_in_text(text: str) -> list[dict]:
    known = _tool_names()
    decoder = json.JSONDecoder()
    calls = []
    position = 0
    while (start := text.find("{", position)) != -1:
        try:
            item, end = decoder.raw_decode(text, start)
        except ValueError:
            position = start + 1
            continue
        position = end
        if isinstance(item, dict) and item.get("name") in known:
            arguments = item.get("arguments")
            calls.append(
                {
                    "name": item["name"],
                    "arguments": arguments if isinstance(arguments, dict) else {},
                }
            )
    return calls


class Conversation:
    """One chat session: the message history and the tool loop."""

    def __init__(
        self,
        client,
        runner: ToolRunner | None = None,
        *,
        topic: str | None = None,
        history: list[dict] | None = None,
        on_activity: Callable[[Activity], None] | None = None,
    ) -> None:
        self.client = client
        self.runner = runner or ToolRunner()
        self.topic = topic
        self.on_activity = on_activity
        try:
            account = self.runner.account()
        except (accounts.AccountChoiceError, accounts.AccountNotFoundError):
            account = None  # The user is asked before anything is done.
        self.messages = [
            {"role": "system", "content": _system_prompt(topic, account)},
            *(history or []),
        ]

    def _request(
        self, messages: list[dict], tools: list[dict], *, response_format: dict | None = None,
    ) -> dict:
        activity = self.on_activity
        if activity is not None:
            activity("thinking")
            if stream_chat := getattr(self.client, "stream_chat", None):
                last_token = float("-inf")

                def on_token() -> None:
                    nonlocal last_token
                    now = monotonic()
                    if now - last_token >= 1 / 15:
                        last_token = now
                        activity("token")

                return stream_chat(messages, tools, on_token=on_token, response_format=response_format)
        if response_format is not None:
            return self.client.chat(messages, tools, response_format=response_format)
        return self.client.chat(messages, tools)

    def _run_tool(self, name: str, arguments: dict) -> str:
        result = self.runner.run(name, arguments)
        if self.on_activity is not None:
            details = json.loads(result)
            if details.get("error"):
                self.on_activity("error")
            elif name == "close_trade" and details.get("outcome") == "win":
                self.on_activity("success")
        return result

    def _context(self) -> list[dict]:
        """Return the system prompt and recent messages, starting at a user message."""
        if len(self.messages) <= MAX_CONTEXT_MESSAGES + 1:
            return self.messages
        start = len(self.messages) - MAX_CONTEXT_MESSAGES
        while start > 1 and self.messages[start]["role"] != "user":
            start -= 1
        return [self.messages[0], *self.messages[start:]]

    @staticmethod
    def _not_taken_arguments(text: str) -> dict:
        arguments = {"reason": text.strip()}
        if match := _TRADE_ID_PATTERN.search(text):
            arguments["trade_id"] = match.group()
        return arguments

    def _answer_from_tool(self, name: str, arguments: dict) -> str:
        """Run a tool directly and reply from its result, without the model."""
        result = self._run_tool(name, arguments)
        reply = _result_reply(result)
        if reply is None:
            details = json.loads(result)
            if details.get("declined"):
                reply = "OK, I've left that as it was."
            elif details.get("trades_waiting_to_close"):
                waiting = ", ".join(details["trades_waiting_to_close"])
                reply = f"Which one do you mean? These are waiting: {waiting}."
            else:
                reply = f"I couldn't do that: {details.get('error')}"
        self.messages.append({"role": "assistant", "content": reply})
        return reply

    def _update_saved_details(self, update: dict) -> str:
        """Save changed details and report what really happened, without the model."""
        result = json.loads(self._run_tool("setup_account", update))
        if result.get("saved"):
            return "Done, I'll remember that."
        if result.get("declined"):
            return "OK, I've left your details as they were."
        return f"I couldn't save that: {result.get('error')}"

    def _instrument_details(self, text: str) -> str | None:
        """Take instrument details straight from the message, without the model."""
        runner = self.runner
        waiting = runner.pending_instrument or runner.pending_plan or {}
        details = instrument_text.read(
            text,
            waiting.get("symbol"),
            runner.missing_instrument_fields() if waiting else None,
        )
        if details is None:
            return None
        result = runner.add_instrument_details(details)
        if result is None:
            return self._reply(runner.instrument_request(details["symbol"]))
        if reply := _result_reply(result):
            return self._reply(reply)
        outcome = json.loads(result)
        if outcome.get("error"):
            return self._reply(f"I couldn't do that: {outcome['error']}")
        if outcome.get("declined"):
            return self._reply("OK, I've left that as it was.")
        return self._reply(f"{details['symbol']} is saved.")

    def _record_closed_trade(self, text: str) -> str | None:
        """Extract closing details with forced JSON; notes come straight from the user."""
        message = self._request(
            [
                {"role": "system", "content": _CLOSE_INSTRUCTIONS},
                {"role": "user", "content": text},
            ],
            [],
            response_format=_CLOSE_FIELDS,
        )
        try:
            fields = json.loads(message.get("content") or "")
        except ValueError:
            return None
        if not isinstance(fields, dict):
            return None
        arguments = {key: value for key, value in fields.items() if value is not None}
        arguments.pop("notes", None)
        arguments["notes"] = bullet_notes(text)
        result = self._run_tool("close_trade", arguments)
        self.messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "close_trade", "arguments": arguments}}
                ],
            }
        )
        self.messages.append(
            {"role": "tool", "tool_name": "close_trade", "content": result}
        )
        return result

    def _reply(self, reply: str) -> str:
        self.messages.append({"role": "assistant", "content": reply})
        return reply

    def _about_accounts(self, text: str, account: dict | None, update: dict) -> str | None:
        """Answer about accounts from Python's records, so the model never guesses."""
        if update:
            return None
        if account_scope.is_admin_request(text):
            return ADMIN_REPLY
        if account_scope.is_accounts_question(text):
            key = account["account_key"] if account else None
            console.show(f"\n{account_scope.accounts_summary(key)}\n")
            return "Those are your accounts. Paper and live results are never added together."
        if account is not None and account_scope.is_new_account_request(text):
            created = prompts.ask_new_account()
            return (
                f"{accounts.display_name(created)} is set up. This chat stays on "
                f"{accounts.display_name(account)}: start a new chat for the new account."
            )
        return None

    def _about_dashboard(
        self, text: str, account: dict, request: dashboard.Request
    ) -> str:
        """The dashboard as text, for plain chat. The app opens its screen instead."""
        if request.help:
            return dashboard.HOW
        named = request.account
        if named and named["account_key"] != account["account_key"]:
            return (
                f"This chat is {accounts.display_name(account)}, and that sounds like "
                f"{accounts.display_name(named)}, so I haven't shown it. Use that account's "
                "chat, or: aria dashboard --account NAME"
            )
        today = datetime.now(timezone.utc).date()
        try:
            if request.period:
                period = periods.parse(request.period, today)
            else:
                period = dashboard.ask_period(today)
            console.show(f"\n{dashboard.as_text(dashboard.for_account(account, period))}\n")
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            return f"I couldn't do that: {error}"
        return "That's calculated by Python from your journals."

    def _about_insights(self, request: insight_questions.Request) -> str:
        """Every account's journals, compared by Python. Read-only, so any chat can ask."""
        try:
            shown, reply = insight_report.answer(request)
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            return f"I couldn't do that: {error}"
        if shown:
            console.show(f"\n{shown}\n")
        return reply

    def _about_rules(self, text: str, account: dict) -> str:
        """Rules are read, saved and checked by Python, so the model can't claim one."""
        # "for all live accounts" says who a rule covers. It isn't another account's name.
        words, _ = rule_text.take_scope(text)
        if other := account_scope.other_account_named(words, account, accounts.list_accounts()):
            return (
                f"This chat is {accounts.display_name(account)}, and that sounds like "
                f"{other}, so I haven't done anything. Use that account's chat for its rules."
            )
        try:
            return rule_book.answer(account, text)
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            return f"I couldn't do that: {error}"

    def send(self, text: str) -> str:
        """Send the user's message, run any requested tools and return ARIA's reply."""
        unchosen = False
        try:
            account = self.runner.account()
        except (accounts.AccountChoiceError, accounts.AccountNotFoundError):
            account, unchosen = None, True
        # saved details may have changed
        self.messages[0]["content"] = _system_prompt(self.topic, account)
        self.messages.append({"role": "user", "content": text})
        if request := dashboard.read_request(text, accounts.list_accounts()):
            if account is None:
                return self._reply(CHOOSE_ACCOUNT)
            return self._reply(self._about_dashboard(text, account, request))
        if rule_book.is_rule_message(text) and not (
            is_decision_question(text) and "rule" not in text.lower()
        ):
            if account is None:
                return self._reply(CHOOSE_ACCOUNT)
            return self._reply(self._about_rules(text, account))
        if not saved_details_update(text) and not is_decision_question(text):
            found = accounts.list_accounts()
            if asked := insight_questions.read_request(text, found, account):
                return self._reply(self._about_insights(asked))
        if _SLASH_COMMAND.fullmatch(text.strip()):
            known = text.strip().lower().split()[0] in ACCOUNT_COMMANDS
            return self._reply(ADMIN_REPLY if known else UNKNOWN_COMMAND)  # never left to the model to pretend
        update = saved_details_update(text)
        if not is_decision_question(text):
            if reply := self._about_accounts(text, account, update):
                return self._reply(reply)
        if unchosen:
            return self._reply(CHOOSE_ACCOUNT)
        if account is not None:
            if other := account_scope.other_account_named(text, account, accounts.list_accounts()):
                return self._reply(
                    f"This chat is {accounts.display_name(account)}, and that sounds like "
                    f"{other}, so I haven't done anything. Use a chat for that account "
                    "(Ctrl+N), or press F3 to change this one's."
                )
        # Recorded only now, so figures meant for another account can't be saved to this one.
        self.runner.record_user_message(text)
        key = account["account_key"] if account else None
        if match := _DELETE_JOURNAL_COMMAND.fullmatch(text.strip()):
            try:
                if key is None:
                    raise accounts.AccountNotFoundError("Set up an account first.")
                trade_id = prompts.confirm_journal_deletion(match[1], key)
                reply = f"Journal {trade_id} deleted." if trade_id else "Deletion cancelled."
            except (ValueError, LookupError, RuntimeError, OSError) as error:
                reply = str(error)
            self.messages.append({"role": "assistant", "content": reply})
            return reply
        if match := _GO_LIVE_COMMAND.fullmatch(text.strip()):
            try:
                if key is None:
                    raise accounts.AccountNotFoundError("Set up an account first.")
                trade_id = prompts.move_to_live(
                    match["first"] or match["second"], key, match["time"]
                )
                reply = f"Trade {trade_id} is now live." if trade_id else "Nothing was changed."
            except (ValueError, LookupError, RuntimeError, OSError) as error:
                reply = str(error)
            return self._reply(reply)
        if (match := _REVIEW_COMMAND.fullmatch(text.strip())) and (
            match["what"] or match["id"] or match["agent1"]
        ):
            try:
                if key is None:
                    raise accounts.AccountNotFoundError("Set up an account first.")
                agent = agents.find(match["agent1"] or match["agent2"])
                journal = agents.journal_to_review(match["id"], key)
                agents.run_review(agent, journal)
                reply = "That's the review."
            except (ValueError, LookupError, RuntimeError, OSError) as error:
                reply = str(error)
            return self._reply(reply)
        if spoken := agents.addressed(text):
            agent, question = spoken
            console.show(f"Asking {agents.connected()[agent]}...")
            try:
                reply = f"{agents.connected()[agent]}: {agents.ask(agent, question)}"
            except (ValueError, LookupError, RuntimeError, OSError) as error:
                reply = str(error)
            return self._reply(reply)
        if match := _CLOSE_COMMAND.fullmatch(text.strip()):
            try:
                if key is None:
                    raise accounts.AccountNotFoundError("Set up an account first.")
                trade_id = closing.close_position(match["id"], key, match["symbol"])
                reply = "That's in your journal now." if trade_id else "Nothing was changed."
            except (ValueError, LookupError, RuntimeError, OSError) as error:
                reply = str(error)
            return self._reply(reply)
        if match := _BACK_TO_PLAN_COMMAND.fullmatch(text.strip()):
            try:
                if key is None:
                    raise accounts.AccountNotFoundError("Set up an account first.")
                trade_id = prompts.move_back_to_plan(match["first"] or match["second"], key)
                reply = (
                    f"Trade {trade_id} is a plan again." if trade_id else "Nothing was changed."
                )
            except (ValueError, LookupError, RuntimeError, OSError) as error:
                reply = str(error)
            return self._reply(reply)
        if key and (reply := positions.answer(text, key)):
            return self._reply(reply)
        if is_decision_question(text):
            self.messages.append({"role": "assistant", "content": DECISION_REPLY})
            return DECISION_REPLY
        if update and account is not None:
            reply = self._update_saved_details(update)
            self.messages.append({"role": "assistant", "content": reply})
            return reply
        if key and is_not_taken_statement(text) and journals.planned_journals(key):
            return self._answer_from_tool("mark_not_taken", self._not_taken_arguments(text))
        if key and (result := self.runner.resume_with_symbol(text)):
            if reply := _result_reply(result):
                return self._reply(reply)
            return self._reply(f"I couldn't do that: {json.loads(result).get('error')}")
        if key and (reply := self._instrument_details(text)):
            return reply
        if is_report_request(text):
            return self._answer_from_tool("show_performance", {"period": text})
        if looks_like_closed_trade(text):
            if reply := _result_reply(self._record_closed_trade(text) or ""):
                self.messages.append({"role": "assistant", "content": reply})
                return reply
        saved_this_turn = False
        for _ in range(MAX_TOOL_ROUNDS):
            message = self._request(self._context(), TOOL_SCHEMAS)
            calls = extract_tool_calls(message)
            if not calls:
                reply = (message.get("content") or "").strip()
                if _UNKNOWN_CALL.fullmatch(reply):
                    reply = UNKNOWN_ACTION  # a tool the model made up, shown as raw JSON
                # The model once reported a position it had invented.
                if key and positions.CLAIM.search(reply):
                    reply = positions.listing(key)
                self.messages.append({"role": "assistant", "content": reply})
                # A model can claim a change it never made, so check before showing it.
                if not saved_this_turn:
                    if _RULE_CLAIM_PATTERN.search(reply):
                        reply = f"{reply}\n\n{NO_RULE_NOTE}"
                    elif _CHANGE_CLAIM_PATTERN.search(reply):
                        reply = f"{reply}\n\n{NOT_CHANGED_NOTE}"
                    elif claims_a_save(reply):
                        reply = f"{reply}\n\n{NOT_SAVED_NOTE}"
                return reply
            self.messages.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": c["name"], "arguments": c["arguments"]}}
                        for c in calls
                    ],
                }
            )
            fixed_reply = None
            for call in calls:
                result = self._run_tool(call["name"], call["arguments"])
                self.messages.append(
                    {"role": "tool", "tool_name": call["name"], "content": result}
                )
                saved_this_turn = saved_this_turn or _tool_saved_something(result)
                fixed_reply = _result_reply(result) or fixed_reply
            if fixed_reply:
                self.messages.append({"role": "assistant", "content": fixed_reply})
                return fixed_reply
        return "Sorry, I got stuck on that one. Could you try saying it another way?"


def selected_model(model: str | None = None) -> str:
    return model or os.environ.get("ARIA_MODEL") or DEFAULT_MODEL


def run_chat(model: str | None = None, account_id: str | None = None) -> int:
    """Run the interactive chat until the user leaves."""
    selected = selected_model(model)
    conversation = Conversation(OllamaClient(selected), ToolRunner(account_id))
    account = accounts.retrieve_active_account(account_id)
    if account and account.get("user_name"):
        print(f"Hi {account['user_name']}.")
    if account:
        print(f"This chat is on {accounts.display_name(account)}.")
    print(f"ARIA (model: {selected}). Say 'exit' to leave. ARIA never places trades.")
    print("Nothing is saved until you see a 'Journal created' or 'Trade closed' line.\n")
    while True:
        try:
            text = input("You: ").strip()
        except EOFError:
            print()
            return 0
        if not text:
            continue
        if text.lower() in {"exit", "quit", "bye"}:
            return 0
        reply = conversation.send(text)
        if reply:
            print(f"\nARIA: {reply}\n")
