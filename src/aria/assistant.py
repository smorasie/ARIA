"""Plain-English chat with ARIA through a local Ollama model."""

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone

from aria import account_repository as accounts
from aria import journal as journals
from aria.tools import TOOL_SCHEMAS, ToolRunner

# Only ever the Ollama service on this machine, so conversations stay local.
OLLAMA_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen3:8b"
MAX_TOOL_ROUNDS = 6
# Older messages stay in the chat but are not sent, so long chats still fit the model.
MAX_CONTEXT_MESSAGES = 24
REQUEST_TIMEOUT_SECONDS = 300

SYSTEM_PROMPT = """You are ARIA, a friendly trading journal and analysis assistant. \
You talk with the user in plain, natural English, like a colleague. Keep replies short.

Rules:
- You never trade. You cannot place, change or cancel orders, and you never tell the \
user to open or close a position. The decision is always theirs.
- You never do trading calculations yourself. Use the tools. Python does the maths.
- Use a tool when the user wants to size a position, set up their account, save an \
instrument, record a closed trade, or look at a journal.
- Never guess a price, time, amount or size. If something is missing, ask for it in \
plain English.
- Never ask for exchange rates. The tools ask the user directly when one is needed.
- When a tool result says shown_to_user, the user has already seen the figures. Do not \
repeat or recalculate them; add a brief comment at most.
- If a tool returns an error, explain it simply or ask for what is needed.
- Never work out statistics yourself. Use show_performance.
- If a journal field is empty or null, say it was not recorded. Never fill the gap.
- For general conversation, just reply normally. Do not use a tool.

Using tools:
- Read the whole message carefully. If it already contains the details a tool needs, \
use the tool straight away. Never ask for something the user has already told you.
- To use a tool, reply with only this JSON and no other words: \
{{"name": "tool_name", "arguments": {{...}}}}
- "shorting" or "long" describes the direction; the tool works it out from the prices.
- Never ask for the contract multiplier or tick size when planning a trade.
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


def _system_prompt(topic: str | None = None) -> str:
    account = accounts.retrieve_active_account()
    profile = "No account is set up yet."
    if account is not None:
        name = account.get("user_name") or "not given"
        profile = (
            "You already know this about the user, so never ask for it again unless they "
            f"want to change it. The user's name: {name} (your own name is ARIA). "
            f"Their home currency: {account['account_currency']}. "
            f"Their account size: {account['account_size']}. "
            f"Their risk per trade: {account['risk_fraction'] * 100:g}%. "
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
    if match := _SIZE_UPDATE.search(stripped) or _MOVED_MONEY_UPDATE.search(stripped):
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
    r"|\b(?:skipped|passed on)\b.*(?:\b(?:trade|plan|it|that|this)\b|\b\d{6}-\d{4}\b)",
    re.IGNORECASE | re.DOTALL,
)
_REPORT_PATTERN = re.compile(
    r"\b(?:expectancy|win ?rate|performance|stats|statistics|how am i doing|how did i do"
    r"|how have i (?:done|been doing)|best strategy|works? best|best time|worked best)\b"
    r"|\bwhat(?:'s| is| was)\b.*\b(?:p&l|pnl|profit)\b",
    re.IGNORECASE | re.DOTALL,
)
_TRADE_ID_PATTERN = re.compile(r"\b\d{6}-\d{4}\b")
_SAVE_CLAIM_PATTERN = re.compile(
    r"\b(?:saved|updated|recorded|logged|remembered|i'?ve (?:set|changed|noted)"
    r"|i have (?:set|changed|noted)|your new (?:account|balance|risk|size|home|name)"
    r"|your (?:account|balance|risk|home|name)\b[^.!?\n]*\bis now)\b",
    re.IGNORECASE,
)
NOT_SAVED_NOTE = (
    "(Please note: nothing was saved just now. To change your account size, you can say "
    "something like \"my account is 8500 now\".)"
)
_SAVED_RESULT_KEYS = ("saved", "journal", "outcome", "not_taken")


def _tool_saved_something(result_text: str) -> bool:
    try:
        result = json.loads(result_text)
    except ValueError:
        return False
    return isinstance(result, dict) and any(result.get(key) for key in _SAVED_RESULT_KEYS)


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
    if not isinstance(result, dict) or not result.get("shown_to_user"):
        return None
    if result.get("report"):
        return "Those figures are calculated directly from your journals."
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
        self, messages: list[dict], tools: list[dict], response_format: dict | None = None
    ) -> dict:
        """Send messages; ``response_format`` forces JSON matching a schema."""
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": False,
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
    ) -> None:
        self.client = client
        self.runner = runner or ToolRunner()
        self.topic = topic
        self.messages = [
            {"role": "system", "content": _system_prompt(topic)},
            *(history or []),
        ]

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
        result = self.runner.run(name, arguments)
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
        result = json.loads(self.runner.run("setup_account", update))
        if result.get("saved"):
            return "Done, I'll remember that."
        if result.get("declined"):
            return "OK, I've left your details as they were."
        return f"I couldn't save that: {result.get('error')}"

    def _record_closed_trade(self, text: str) -> str | None:
        """Extract closing details with forced JSON; notes come straight from the user."""
        message = self.client.chat(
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
        result = self.runner.run("close_trade", arguments)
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

    def send(self, text: str) -> str:
        """Send the user's message, run any requested tools and return ARIA's reply."""
        self.runner.record_user_message(text)
        self.messages[0]["content"] = _system_prompt(self.topic)  # saved details may have changed
        self.messages.append({"role": "user", "content": text})
        if is_decision_question(text):
            self.messages.append({"role": "assistant", "content": DECISION_REPLY})
            return DECISION_REPLY
        update = saved_details_update(text)
        if update and accounts.retrieve_active_account() is not None:
            reply = self._update_saved_details(update)
            self.messages.append({"role": "assistant", "content": reply})
            return reply
        if is_not_taken_statement(text) and journals.planned_journals():
            return self._answer_from_tool("mark_not_taken", self._not_taken_arguments(text))
        if is_report_request(text):
            return self._answer_from_tool("show_performance", {"period": text})
        if looks_like_closed_trade(text):
            if reply := _result_reply(self._record_closed_trade(text) or ""):
                self.messages.append({"role": "assistant", "content": reply})
                return reply
        saved_this_turn = False
        for _ in range(MAX_TOOL_ROUNDS):
            message = self.client.chat(self._context(), TOOL_SCHEMAS)
            calls = extract_tool_calls(message)
            if not calls:
                reply = (message.get("content") or "").strip()
                self.messages.append({"role": "assistant", "content": reply})
                # A model can claim a change it never made, so check before showing it.
                if not saved_this_turn and _SAVE_CLAIM_PATTERN.search(reply):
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
                result = self.runner.run(call["name"], call["arguments"])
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


def run_chat(model: str | None = None) -> int:
    """Run the interactive chat until the user leaves."""
    selected = selected_model(model)
    conversation = Conversation(OllamaClient(selected))
    account = accounts.retrieve_active_account()
    if account and account.get("user_name"):
        print(f"Hi {account['user_name']}.")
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
