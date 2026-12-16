"""The dashboard screen: one account at a time, over any period."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Footer, Static

from aria import account_repository as accounts
from aria import analysis, dashboard, periods, plot, rules
from aria.tui import panels
from aria.tui.dialogs import Dialog
from aria.tui.theme import BADGE_TEXT, DIM, GAIN_WASH, GREEN, LOSS_WASH, RED

REFRESH_SECONDS = 30

_INKS = {
    plot.GAIN: GREEN, plot.LOSS: RED, plot.ZERO: DIM, plot.LABEL: DIM,
    plot.VALUE: "bold", plot.CURSOR: "bold",
}
_WASHES = {plot.GAIN: GAIN_WASH, plot.LOSS: LOSS_WASH}
_SIGNS = {dashboard.UP: GREEN, dashboard.DOWN: RED}


def _fit(start: Text, chips: list[Text], width: int, gap: int = 1) -> Text:
    """Lay chips out across lines without splitting one."""
    text, used = start.copy(), start.cell_len
    for number, chip in enumerate(chips):
        if number:
            if used + gap + chip.cell_len > width:
                text.append("\n")
                used = 0
            else:
                text.append(" " * gap)
                used += gap
        elif used and used + chip.cell_len > width:
            text.append("\n")
            used = 0
        text.append_text(chip)
        used += chip.cell_len
    return text


class GainsChart(Widget, can_focus=True):
    """The gains line. The arrow keys or the mouse pick out one trade."""

    BINDINGS = [
        Binding("left", "step(-1)", "Trade", key_display="←/→"),
        Binding("right", "step(1)", show=False),
    ]

    class Picked(Message):
        def __init__(self, index: int | None) -> None:
            super().__init__()
            self.index = index

    def __init__(self, **options) -> None:
        super().__init__(**options)
        self.view: dashboard.View | None = None
        self.cursor: int | None = None
        self._plot: plot.Plot | None = None

    def show(self, view: dashboard.View) -> None:
        def ids(shown: dashboard.View | None) -> list[str]:
            return [point.trade.trade_id for point in shown.points] if shown else []

        if ids(view) != ids(self.view):
            self.cursor = None  # it would point at a different trade
        self.view = view
        self.refresh()

    def render(self) -> Text:
        width, height = self.content_size
        self._plot = None
        if self.view is None:
            return Text("Reading your journals…", style=DIM)
        if not self.view.points:
            return Text(dashboard.empty_text(self.view), style=DIM)
        if width < plot.MIN_WIDTH or height < plot.MIN_HEIGHT:
            return Text("Not enough room for the graph.", style=DIM)
        self._plot = dashboard.graph(self.view, width, height, self.cursor)
        text = Text(no_wrap=True, overflow="crop", end="")
        for number, row in enumerate(self._plot.rows):
            if number:
                text.append("\n")
            for cell in row:
                style = _INKS.get(cell.tone, "")
                if cell.wash:
                    style = f"{style} on {_WASHES[cell.wash]}".strip()
                text.append(cell.char, style)
        return text

    def pick(self, index: int | None) -> None:
        if index != self.cursor:
            self.cursor = index
            self.refresh()
            self.post_message(self.Picked(index))

    def action_step(self, step: int) -> None:
        if not self.view or not self.view.points:
            return
        last = len(self.view.points) - 1
        if self.cursor is None:
            self.pick(last if step < 0 else 0)
        else:
            self.pick(min(last, max(0, self.cursor + step)))

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._plot:
            if (offset := event.get_content_offset(self)) is not None:
                self.pick(self._plot.nearest(offset.x))


class PeriodDialog(Dialog):
    """Any period, typed. Dismissed with the words, as periods move with the date."""

    title_text = " Any period "
    intro = f"For example: {periods.EXAMPLES}."
    save_label = "Show"

    def __init__(self, current: str = "") -> None:
        super().__init__()
        self.current = current

        def readable(text: str) -> str:
            periods.parse(text, datetime.now(timezone.utc).date())
            return text

        self.fields = [("period", "Period", "last 10 days", readable)]

    def initial(self, field_id: str) -> str:
        return self.current

    def save(self, values: dict) -> str:
        return values["period"]


class DashboardScreen(Screen):
    """Read-only. Looking at another account here doesn't change any chat's account."""

    AUTO_FOCUS = "#gains"
    BINDINGS = [
        Binding("escape", "close", "Back"),
        Binding("f5", "close", "Back", show=False),
        Binding("q", "close", "Back", show=False),
        Binding("a", "next_account", "Account"),
        Binding("slash,c", "custom", "Any period", key_display="/"),
        Binding("t", "table", "Trades"),
        *(Binding(key, f"period('{key}')", name, show=False) for key, name, _ in periods.PRESETS),
    ]

    def __init__(
        self,
        account_key: str | None = None,
        spec: str = "all",
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        super().__init__()
        self.account_key = account_key
        self.spec = spec  # words, so "last 7 days" stays right past midnight
        self.clock = clock
        self.view: dashboard.View | None = None
        self._loaded: tuple | None = None
        self._shown: list[dict] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="dash-head"):
            yield Static(id="dash-accounts")
            yield Static(id="dash-balance", markup=False)
            yield Static(id="dash-periods")
        with VerticalScroll(id="dash-body", can_focus=False):
            with Horizontal(id="dash-columns"):
                with Vertical(id="dash-main"):
                    yield Static(id="dash-title", markup=False)
                    yield GainsChart(id="gains")
                    yield Static(id="dash-readout", markup=False)
                    with VerticalScroll(id="dash-table"):
                        yield Static(id="dash-trades", markup=False)
                with VerticalScroll(id="dash-side"):
                    yield Static(id="dash-summary", markup=False)
        yield Footer(show_command_palette=False, compact=True)

    def on_mount(self) -> None:
        self._show_periods()
        self.reload()
        self.set_interval(REFRESH_SECONDS, self.reload)

    def reload(self) -> None:
        self.run_worker(self._load(), group="dashboard", exclusive=True)

    async def _load(self) -> None:
        def read() -> tuple:
            return analysis.load_journal_data(), accounts.list_accounts(), rules.list_rules()

        try:
            self._loaded = await asyncio.to_thread(read)
            self._show()
        except (ValueError, LookupError, RuntimeError, OSError) as error:
            self.notify(str(error), severity="error", markup=False)

    def _show(self) -> None:
        if self._loaded is None:
            return
        data, found, found_rules = self._loaded
        if not found:
            self.notify("No account is set up.")
            self.dismiss()
            return
        # Live first, as in the side panel.
        ordered = sorted(found, key=lambda item: item["kind"] != "live")
        self._shown = ordered
        chosen = next((a for a in found if a["account_key"] == self.account_key), ordered[0])
        self.account_key = chosen["account_key"]
        now = self.clock()
        self.view = dashboard.build(
            data, chosen, periods.parse(self.spec, now.date()), found_rules, now
        )
        self._show_accounts()
        self.query_one("#dash-balance", Static).update(dashboard.account_line(chosen))
        self.query_one("#dash-title", Static).update(self._title(self.view))
        self.query_one("#dash-summary", Static).update(self._summary(self.view))
        self.query_one("#dash-trades", Static).update(self._trades(self.view))
        chart = self.query_one(GainsChart)
        chart.show(self.view)
        self._show_readout(chart.cursor)

    def _head_width(self) -> int:
        padding = 2 if self.size.width < 72 else 4
        return max(20, self.size.width - padding)

    def _show_accounts(self) -> None:
        chips = []
        for account in self._shown:
            if account["account_key"] == self.account_key:
                chip = panels.badge(account)
            else:
                chip = Text.assemble((accounts.display_name(account), DIM))
            # Plain meta, not a link, as links would replace the colours.
            chip.stylize(Style.from_meta({"pick_account": account["account_key"]}))
            chips.append(chip)
        title = Text.assemble(("DASHBOARD  ", f"bold {RED}"))
        text = _fit(title, chips, self._head_width(), gap=3)
        self.query_one("#dash-accounts", Static).update(text)

    def _show_periods(self) -> None:
        options = list(periods.PRESETS)
        custom = all(words != self.spec for _, _, words in options)
        options.append(("/", self.spec if custom else "any period", None))
        chips = []
        for key, name, words in options:
            on = custom if words is None else words == self.spec
            selected = f"bold {BADGE_TEXT} on {RED}"
            chip = Text.assemble(
                (f" {key}", selected if on else f"bold {RED}"),
                (f" {name} ", selected if on else ""),
            )
            chip.stylize(Style.from_meta({"pick_period": key}))
            chips.append(chip)
        text = _fit(Text.assemble(("Show ", DIM)), chips, self._head_width())
        self.query_one("#dash-periods", Static).update(text)

    def on_resize(self) -> None:
        self._show_periods()
        if self._shown:
            self._show_accounts()

    def on_click(self, event: events.Click) -> None:
        meta = event.style.meta
        if key := meta.get("pick_account"):
            self.action_account(key)
        elif key := meta.get("pick_period"):
            if key == "/":
                self.action_custom()
            else:
                self.action_period(key)

    @staticmethod
    def _title(view: dashboard.View) -> Text:
        text = Text()
        if view.points:
            style = GREEN if view.total > 0.004 else RED if view.total < -0.004 else ""
            text.append(dashboard.headline(view), f"bold {style}".strip())
            text.append("\n")
        text.append(dashboard.heading(view), DIM)
        return text

    @staticmethod
    def _summary(view: dashboard.View) -> Text:
        text = Text.assemble(("SUMMARY", f"bold {RED}"))
        if not view.points:
            text.append("\nNothing in this period.", DIM)
        for label, value, sign in dashboard.summary_rows(view):
            text.append(f"\n{label:<15}", DIM)
            text.append(value, _SIGNS.get(sign, ""))
        for note in dashboard.notes(view):
            text.append(f"\n\n{note}", f"italic {DIM}")
        return text

    @staticmethod
    def _trades(view: dashboard.View) -> Text:
        if not view.points:
            return Text(dashboard.empty_text(view), style=DIM)
        head = f"{'Trade':<14}{'Symbol':<10}{'Result':>11}{'Total':>12}"
        text = Text.assemble((head, DIM))
        for point in reversed(view.points):
            trade = point.trade
            text.append(f"\n{trade.trade_id:<14}{trade.symbol[:9]:<10}")
            for value, width in ((trade.net_pnl, 11), (point.running, 12)):
                style = GREEN if value > 0.004 else RED if value < -0.004 else ""
                text.append(f"{dashboard.money(value):>{width}}", style)
            if trade.trade_id in view.broken:
                text.append("  ✗ rule", RED)
        return text

    def _show_readout(self, index: int | None) -> None:
        readout = self.query_one("#dash-readout", Static)
        view = self.view
        if not view or not view.points:
            readout.update("")
        elif index is None or index >= len(view.points):
            readout.update(Text("← → or the mouse picks out a trade.", style=DIM))
        else:
            readout.update(dashboard.point_text(view, index))

    def on_gains_chart_picked(self, message: GainsChart.Picked) -> None:
        self._show_readout(message.index)

    def set_period(self, words: str) -> None:
        self.spec = words
        self._show_periods()
        self._show()

    def action_period(self, key: str) -> None:
        self.set_period(next(words for preset, _, words in periods.PRESETS if preset == key))

    def action_custom(self) -> None:
        def chosen(words: str | None) -> None:
            if words:
                self.set_period(words)

        presets = {words for _, _, words in periods.PRESETS}
        self.app.push_screen(PeriodDialog("" if self.spec in presets else self.spec), chosen)

    def action_account(self, key: str) -> None:
        self.account_key = key
        self._show()

    def action_next_account(self) -> None:
        if self.view:
            keys = [account["account_key"] for account in self._shown]
            self.action_account(keys[(keys.index(self.account_key) + 1) % len(keys)])

    def action_table(self) -> None:
        table = self.query_one("#dash-table", VerticalScroll)
        chart = self.query_one(GainsChart)
        showing = not table.display
        table.display = showing
        chart.display = self.query_one("#dash-readout").display = not showing
        (table if showing else chart).focus()

    def action_close(self) -> None:
        self.dismiss()
