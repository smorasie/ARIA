"""The app's colours. Change them here."""

from textual.theme import Theme

RED = "#ff687c"
GREEN = "#61e6a6"
YELLOW = "#f4c66b"
DIM = "#9da6b7"
ERROR = "#ff8996"
PAPER = "#8697b2"
BADGE_TEXT = "#0b0e14"
SURFACE = "#11151d"
LINE = "#323b4c"
# Faint fills between the gains line and zero.
GAIN_WASH = "#14291f"
LOSS_WASH = "#2b171d"

THEME = Theme(
    name="aria",
    dark=True,
    primary=RED,
    secondary=PAPER,
    accent=RED,
    foreground="#e6eaf1",
    background=BADGE_TEXT,
    surface=SURFACE,
    panel="#1a202b",
    success=GREEN,
    warning=YELLOW,
    error=ERROR,
    variables={
        "line": LINE,
        "dim": DIM,
        "selection": "#362632",
        "footer-key-foreground": RED,
        "footer-description-foreground": DIM,
        "footer-background": SURFACE,
        "scrollbar": LINE,
        "scrollbar-hover": RED,
        "scrollbar-active": RED,
        "scrollbar-background": SURFACE,
        "block-cursor-background": "#493342",
        "block-cursor-foreground": "#ffffff",
        "block-cursor-blurred-background": "#362632",
        "block-cursor-blurred-foreground": "#ffffff",
    },
)
