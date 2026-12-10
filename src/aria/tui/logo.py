"""ARIA's logo: the robot and wordmark from artifacts/aria-concept.jpeg.

Each character below is one pixel. Two rows of pixels share a line of text, drawn with
Unicode half-blocks: the upper pixel is the text colour, the lower the background.
"""

from rich.style import Style
from rich.text import Text

PALETTE = {
    "G": "#00ff87",  # bright green
    "L": "#6dff8e",  # body green
    "Y": "#ffe45c",  # light on the head
    "C": "#12b5d0",  # shaded side
    "t": "#1a8fae",  # deeper shade
    "B": "#00cfff",  # wordmark blue
    "T": "#1fdcb4",  # wordmark teal
    "O": "#ffc800",  # wordmark yellow
    "s": "#8b949e",  # headphones
    "d": "#4b515c",  # headphone shade
    "W": "#f4f6f8",
    "P": "#ff5c85",  # cheeks
    "K": "#0b0b0d",  # eyes and mouth
}

MASCOT = """
........GG.....................
........GLG....................
.........GLG...................
..........GG...................
............G............W.....
............G...........WWW....
........dssssssssssssd...W.....
......sds............sds.......
.....sd..LLLLLLLYYYYL..ds....G.
....sd.CCCLLLLLLLYYYYYL.ds...G.
...sd.CCCLLLLLLLLYWYYYLL.ds.GGG
...s.CCCLLLLLLLLLLYWYYLLL.s.GLG
..sd.CCLLLLLLLLLLLLLYYLLL.s.GLG
..sd.CCLLLLLLLLLLLLLLYLLL.s.GLG
dddW.CLLLKKKLLLLLLKKKLLLY.W.GLG
dddW.CLLLKWKLLLLLLKWKLLLY.W.GGG
dddW.CLLLKKKLLLLLLKKKLLLL.W..G.
.ddW.CLLLKKKLLLLLLKKKLLLL.W..G.
..d..CPPPLLLKLKKLKLLLPPPL......
.....CPPPLLLLKLLKLLLLPPPL.YLLG.
..GC.CLLLLLLLLLLLLLLLLLLLLLLG..
.GCCCCLLKKKLLLLLLLLLLLLLLLLG...
.GCCCLLLKKKLLLLLLLLLLLLLLG.....
GCCCCCLLLLYYKLLLLLLLLLLLCG.....
GCtCCCKLLLLYKLLLLLLLLLLCCG.....
GCttCCCKKKKKLLLLLLLLLLCCCG.....
.GCttCCCCCCCLLLLLLLLLLCCG......
.dGGCCCCCCCCCCCCCCCCCCCGG.d....
....GGGCCCCCCCCCCCCCCGGG.......
dddd.d.GGGGGGGGGGGGGGG.dddd....
""".split()

# The head on its own, for shorter terminals.
MASCOT_HEAD = [row[:25] + "." * 6 if n in (0, 13) else row for n, row in enumerate(MASCOT[6:20])]

# The first A carries the rising chart line and the I is a candlestick, as in the concept.
WORDMARK = """
..................O..........
.................OOO.........
..GGGGG..BBBBB....O...TGGGG..
.GGG.GGG.BB..BB......TTG.GGG.
.GG...GG.BB..BB..OOO.TT...GG.
.GG..G...BB..BB..OOO.TT...GG.
.GG.G.GG.BBBBB...OOO.TTTTTTT.
.G.G..GG.tt.BB...OOO.BB...TT.
..G...GG.tt..BB..OOO.BB...TT.
.GG...GG.tt..BB..OOO.BB...TT.
""".split()


def render(pixels: list[str]) -> Text:
    """Draw an even number of pixel rows as half-block text."""
    text = Text(no_wrap=True)
    for upper_row, lower_row in zip(pixels[::2], pixels[1::2], strict=True):
        if text:
            text.append("\n")
        for upper, lower in zip(upper_row, lower_row, strict=True):
            top, bottom = PALETTE.get(upper), PALETTE.get(lower)
            if top and bottom:
                text.append("▀", Style(color=top, bgcolor=bottom))
            elif top:
                text.append("▀", Style(color=top))
            elif bottom:
                text.append("▄", Style(color=bottom))
            else:
                text.append(" ")
    return text
