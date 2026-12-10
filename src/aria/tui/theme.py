"""The app's colours. Change them here."""

from textual.theme import Theme

RED = "#ef2d45"
GREEN = "#00ff87"
YELLOW = "#ffc800"
DIM = "#8a8a93"

THEME = Theme(
    name="aria",
    dark=True,
    primary=RED,
    secondary="#8f1d2c",
    accent=RED,
    foreground="#dedee3",
    background="#08080a",
    surface="#0f0f12",
    panel="#16161a",
    success=GREEN,
    warning=YELLOW,
    error="#ff6b7d",
    variables={
        "line": "#4a1820",
        "dim": DIM,
        "footer-key-foreground": RED,
        "footer-background": "#0f0f12",
        "scrollbar": "#4a1820",
        "scrollbar-hover": RED,
        "scrollbar-active": RED,
        "scrollbar-background": "#0f0f12",
        "block-cursor-background": "#4a1820",
        "block-cursor-foreground": "#ffffff",
        "block-cursor-blurred-background": "#2a0f14",
        "block-cursor-blurred-foreground": "#ffffff",
    },
)
