import numpy as np

from aria.tui import lens_mascot
from aria.tui.braille_mascot import DEFAULT_PALETTE


def test_frame_has_a_glyph_and_a_grey_for_every_cell():
    index, shade = lens_mascot.frame(0.0, "working", 80, 24)
    assert index.shape == shade.shape == (24, 80)
    assert index.max() < len(lens_mascot.RAMP)
    assert set(np.unique(shade)) <= {0, 1, 2}


def test_shadow_is_empty_and_the_disk_is_dense():
    rows = lens_mascot.text(0.0, "idle", 110, 34)
    shadow = [row[50:58] for row in rows[12:14]]
    assert all(set(row) <= set(" .:") for row in shadow)
    assert sum(row.count("#") + row.count("%") + row.count("@") for row in rows) > 40


def test_disk_moves_but_the_shape_stays():
    a, _ = lens_mascot.frame(0.0, "thinking", 80, 24)
    b, _ = lens_mascot.frame(0.7, "thinking", 80, 24)
    assert (a != b).any()
    assert ((a > 2) != (b > 2)).mean() < 0.15


def test_strips_cover_the_requested_size():
    strips = lens_mascot.render_strips(0.0, "idle", 60, 20, DEFAULT_PALETTE)
    assert len(strips) == 20
    assert all(strip.cell_length == 60 for strip in strips)
