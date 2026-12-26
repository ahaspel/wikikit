"""wikikit.scan.cut on drawn pages: three columns of "type" (blocks a line
high, white between lines), a running head, and figures placed where a
locator would report them.  The rules the cutter promises: columns from the
gutters, strips never cut through a line nor through a figure, a figure read
inside the strip that holds it and following it as a crop, and the ink's
second opinion reported."""
import numpy as np
from PIL import Image, ImageDraw

from wikikit.scan.cut import INK, plan, without_text


def blank_leaf():
    """A leaf with nothing printed on it, as scans show one: paper, a binding
    shadow down one edge, a darkened rim, and specks of dirt."""
    im = Image.new("L", (W, H), 232)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 70, H), fill=90)                       # the binding's shadow
    d.rectangle((0, 0, W, 50), fill=120)                      # the rim
    rng = np.random.default_rng(1891)
    for x, y in rng.integers((200, 200), (W - 200, H - 200), size=(60, 2)):
        d.ellipse((x, y, x + 4, y + 4), fill=60)              # dirt
    return im


def test_a_leaf_without_text_is_known_and_a_sparse_page_is_not():
    assert without_text(blank_leaf())
    assert not without_text(page())
    # the faintest printed page found: two short lines of a copyright notice
    notice = blank_leaf()
    d = ImageDraw.Draw(notice)
    d.rectangle((700, 1300, 1100, 1322), fill=0)
    d.rectangle((780, 1340, 1020, 1362), fill=0)
    assert not without_text(notice)

W, H = 1800, 2600
COLS = [(60, 600), (630, 1170), (1200, 1740)]
TOP, LINE, LEAD = 140, 22, 32


def page(figures=(), light=()):
    """A page; `figures` are dense blocks (x0, y0, x1, y1) set INTO the type
    (the lines they cover are not drawn); `light` are sparse line drawings."""
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((60, 60, 400, 60 + LINE), fill=0)             # the running head
    d.rectangle((1400, 60, 1740, 60 + LINE), fill=0)
    covered = list(figures) + list(light)
    rng = np.random.default_rng(1897)
    for x0, x1 in COLS:
        for y in range(TOP, H - 120, LEAD):
            # the part of the line no figure covers (an inset leaves the rest)
            spans = [(x0, x1)]
            for fx0, fy0, fx1, fy1 in covered:
                if fy0 - LEAD < y < fy1:
                    spans = [(s, min(e, fx0 - 30)) for s, e in spans if s < fx0 - 30] + \
                            [(max(s, fx1 + 30), e) for s, e in spans if e > fx1 + 30]
            for s, e in spans:
                wx = s
                while wx < e - 20:                            # words, spaced as type is:
                    ww = int(rng.integers(25, 90))            # irregularly, so no white
                    d.rectangle((wx, y, min(e, wx + ww), y + LINE), fill=0)   # river runs
                    wx += ww + int(rng.integers(8, 16))       # down the column
    for x0, y0, x1, y1 in figures:
        for yy in range(y0, y1, 3):                           # hatching: no white row
            d.line((x0, yy, x1, yy + 2), fill=0, width=2)
    for x0, y0, x1, y1 in light:
        for k in range(0, x1 - x0, 60):                       # a few thin strokes
            d.line((x0 + k, y0, x0 + k + 40, y1), fill=0, width=1)
    return im


def dark(im):
    return np.asarray(im) < INK


def test_three_columns_and_strips_cut_only_in_white():
    im = page()
    p = plan(im, [], max_h=700, angle=0.0)
    assert p.items[0].kind == "head"
    assert sorted({i.column for i in p.items if i.kind == "text"}) == [1, 2, 3]
    d = dark(im)
    body = p.items[1:]
    assert all(i.box[3] - i.box[1] <= 700 for i in body)
    cuts = [(a, b) for a, b in zip(body, body[1:]) if a.column == b.column]
    assert cuts
    for a, b in cuts:
        # where one strip ends the next begins, on a row with no ink in the column
        assert a.box[3] == b.box[1]
        assert not d[b.box[1], b.box[0]:b.box[2]].any(), (a, b)


def test_a_figure_is_read_inside_its_strip_and_follows_it_as_a_crop():
    fig = (630, 900, 1170, 1250)
    im = page(figures=[fig])
    located = [{"box": [640, 905, 1160, 1245], "caption": None, "inset": False}]
    p = plan(im, located, max_h=700, angle=0.0)
    figs = [i for i in p.items if i.kind == "figure"]
    assert len(figs) == 1 and figs[0].column == 2
    holder = p.items[p.items.index(figs[0]) - 1]
    assert holder.kind == "text" and holder.column == 2
    hx0, hy0, hx1, hy1 = holder.box
    assert hy0 <= 900 and hy1 >= 1250                  # the strip holds the whole figure
    fx0, fy0, fx1, fy1 = figs[0].box
    assert fx0 <= 640 and fy0 <= 905 and fx1 >= 1160 and fy1 >= 1245   # the crop: the located box
    assert p.disagreements == {}                      # the ink sees it too


def test_no_strip_is_cut_through_a_figure_or_its_caption():
    im = page(figures=[(630, 900, 1170, 1200)])
    d = ImageDraw.Draw(im)
    d.rectangle((760, 1215, 1040, 1215 + LINE), fill=0)           # the caption line
    located = [{"box": [640, 905, 1160, 1195], "caption": [760, 1213, 1040, 1239], "inset": False}]
    for max_h in (300, 700, 1100):
        p = plan(im, located, max_h=max_h, angle=0.0)
        for i in p.items:
            if i.kind == "text" and i.column == 2:
                assert not (900 < i.box[3] < 1239), (max_h, i)      # no cut inside figure + caption
        assert not [i for i in p.items if i.kind == "caption"]


def test_an_inset_and_the_text_beside_it_are_one_strip():
    im = page(figures=[(1450, 1000, 1740, 1300)])
    located = [{"box": [1455, 1005, 1735, 1295], "caption": None, "inset": True}]
    items = [i for i in plan(im, located, max_h=700, angle=0.0).items if i.column == 3]
    k = next(n for n, i in enumerate(items) if i.kind == "figure")
    holder = items[k - 1]
    assert holder.kind == "text" and holder.box[0] == items[0].box[0]   # the column's full width
    assert holder.box[1] <= 1000 and holder.box[3] >= 1300


def test_a_column_read_whole_is_one_strip_with_its_figures_after_it():
    im = page(figures=[(630, 900, 1170, 1250), (630, 1600, 1170, 1900)])
    located = [{"box": [640, 905, 1160, 1245], "caption": None, "inset": False},
               {"box": [640, 1605, 1160, 1895], "caption": None, "inset": False}]
    p = plan(im, located, max_h=None, angle=0.0)
    col2 = [i for i in p.items if i.column == 2]
    assert [i.kind for i in col2] == ["text", "figure", "figure"]
    assert [i.name for i in col2] == ["c2s1", "c2f1", "c2f2"]
    assert [i.box[1] < 1000 for i in col2[1:]] == [True, False]       # in reading order
    assert {i.column for i in p.items if i.kind == "text"} == {1, 2, 3}
    assert all(len([i for i in p.items if i.column == c]) >= 1 for c in (1, 3))




def test_a_light_engraving_the_ink_cannot_see_is_a_disagreement():
    im = page(light=[(70, 700, 590, 1000)])
    located = [{"box": [70, 700, 590, 1000], "caption": None, "inset": False}]
    p = plan(im, located, angle=0.0)
    assert [i for i in p.items if i.kind == "figure"]
    assert p.disagreements == {1: (1, 0)}


# ── a list of writers: two declared columns of short rows ───────────────────

LIST_COLS = [(60, 880), (920, 1740)]
RULE_X = 900


def list_page(title=True, footnote=False, rule=True):
    """Rows of "initials . . . name": the initials, dot leaders, the name — a
    blank as wide as a gutter inside every row, where a finder looks for one.
    A centred title across both columns, a footnote across the foot, a rule
    (tilted a little, as scanned rules are) between the columns."""
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((60, 60, 400, 60 + LINE), fill=0)                     # the running head
    top = TOP
    if title:
        d.rectangle((560, top, 860, top + 2 * LINE), fill=0)          # LIST OF
        d.rectangle((940, top, 1240, top + 2 * LINE), fill=0)         # WRITERS: its word space on the cut
        top += 3 * LEAD
    first = top
    last = H - 400 if footnote else H - 120
    for x0, x1 in LIST_COLS:
        for y in range(top, last, LEAD):
            d.rectangle((x0, y, x0 + 110, y + LINE), fill=0)          # initials
            for dx in range(x0 + 300, x0 + 360, 15):                  # leaders
                d.rectangle((dx, y + LINE - 4, dx + 3, y + LINE), fill=0)
            d.rectangle((x0 + 380, y, x1 - 140, y + LINE), fill=0)    # the name
    if rule:
        d.line((RULE_X, first, RULE_X + 4, last), fill=0, width=3)
    if footnote:
        d.rectangle((60, H - 300, 1740, H - 300 + LINE), fill=0)
    return im


def _columns_of(p):
    return sorted({(i.box[0], i.box[2]) for i in p.items if i.column > 0})


def test_declared_columns_are_cut_at_their_division_not_beside_the_leaders():
    found = plan(list_page(title=False), [], angle=0.0)
    assert len(_columns_of(found)) > 2                               # the ink alone is misled
    p = plan(list_page(title=False), [], angle=0.0, n_columns=2)
    first, second = ([i.box for i in p.items if i.column == n] for n in (1, 2))
    assert first and second and {i.column for i in p.items if i.column} == {1, 2}
    # in the white between them, each strip to its own piece of the tilted rule
    assert all(880 - 140 <= box[2] <= 920 for box in first) and all(880 - 140 <= box[0] <= 920 for box in second)


def test_a_shadow_down_the_edge_does_not_hide_the_gutter():
    """It inks every row, and joined the lines into one with ink everywhere:
    the page was cut in equal parts, through its columns (Century vol. 2
    p. 913).  The columns stand off the page's equal parts, as they did there."""
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((60, 60, 400, 60 + LINE), fill=0)
    for x0, x1 in ((260, 760), (800, 1300), (1340, 1780)):
        for y in range(TOP, H - 120, LEAD):
            for x in range(x0, x1 - 30, 40):                          # words, a space after each
                d.rectangle((x, y, x + 28, y + LINE), fill=0)
    for y in range(TOP, H - 120, 12 * LEAD):                          # a headword hangs into each
        d.rectangle((720, y, 810, y + LINE), fill=0)
        d.rectangle((1260, y, 1350, y + LINE), fill=0)
    d.rectangle((0, TOP - 40, 24, H), fill=0)
    p = plan(im, [], angle=0.0, n_columns=3)
    cuts = [a for a, _ in _columns_of(p)][1:]
    assert len(cuts) == 2 and 740 <= cuts[0] <= 805 and 1280 <= cuts[1] <= 1345


def test_a_column_lost_to_faint_print_is_placed_by_the_declared_width():
    """The right half of column 1 has faded to nothing: white from its middle
    to the gutter, which a word overhangs, so the blankest place is inside the
    column (Century vol. 8 p. 7002).  The other gutter shows, and the book says
    how far apart they stand."""
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((60, 60, 400, 60 + LINE), fill=0)
    for x0, x1 in ((60, 480), (650, 1180), (1220, 1740)):
        for y in range(TOP, H - 120, LEAD):
            d.rectangle((x0, y, x1, y + LINE), fill=0)
    for y in range(TOP, H - 120, 8 * LEAD):
        d.rectangle((560, y, 650, y + LINE), fill=0)
    free = [a for a, _ in _columns_of(plan(im, [], angle=0.0, n_columns=3))][1:]
    told = [a for a, _ in _columns_of(plan(im, [], angle=0.0, n_columns=3, column_width=570))][1:]
    assert free[0] < 560                                             # the ink alone is misled
    assert 600 <= told[0] <= 655 and 1180 <= told[1] <= 1225


LISTS = [(130 + 280 * i, 130 + 280 * i + 200) for i in range(6)]


def six_lists(pale=False, shadow=False, flecks=False):
    """Six narrow lists of words; `pale`: the type fades toward the page's left
    side, as a curled leaf is scanned; `shadow`: past the last list the
    binding's dark line, and the edge of the next leaf's type beyond it;
    `flecks`: a speck at the pale list's side now and then."""
    im = Image.new("L", (W + 180, H), 232)
    d = ImageDraw.Draw(im)
    d.rectangle((700, 60, 1100, 60 + LINE), fill=20)          # the running head
    rng = np.random.default_rng(1891)
    for i, (x0, x1) in enumerate(LISTS):
        grey = (165, 152, 140, 125, 60, 20)[i] if pale else 20
        for y in range(TOP, H - 120, LEAD):
            d.rectangle((x0, y, x1 - int(rng.integers(0, 80)), y + LINE), fill=grey)
            if shadow:
                d.rectangle((W + 170, y, W + 180, y + LINE), fill=20)
    if shadow:
        d.rectangle((W + 120, 0, W + 125, H), fill=40)
    if flecks:
        for y in range(TOP + 5, H - 120, 260):
            d.rectangle((126, y, 128, y + 5), fill=20)
    return im


def _six(im):
    return _columns_of(plan(im, [], angle=0.0, n_columns=6, column_width=280))


def _holds_the_lists(cols):
    return len(cols) == 6 and all(a <= x0 and x1 <= b for (a, b), (x0, x1) in zip(cols, LISTS))


def test_a_list_printed_pale_at_the_pages_side_is_no_margin():
    im = six_lists(pale=True)
    assert _holds_the_lists(_six(im))
    assert _six(im)[0][0] < LISTS[0][0]                       # paper left outside the type


def test_the_shadow_of_the_binding_is_no_column_rule():
    assert _holds_the_lists(_six(six_lists(shadow=True)))


def test_a_gutter_is_not_looked_for_past_half_a_column():
    assert _holds_the_lists(_six(six_lists(pale=True, shadow=True)))


def test_a_pale_column_is_cut_between_its_lines():
    p = plan(six_lists(pale=True, flecks=True), [], angle=0.0, n_columns=6, column_width=280)
    seams = [i.box[1] for i in p.items if i.column == 1 and i.kind == "text"][1:]
    assert seams and all((y - TOP) % LEAD > LINE for y in seams)


def test_one_declared_column_is_the_whole_width():
    p = plan(list_page(title=False), [], angle=0.0, n_columns=1)
    assert len(_columns_of(p)) == 1


# The title's box as the model gives it: roughly on the type, a little short of
# its foot (snapping must find the white beside it, not cut through it).
TITLE_BOX = [540, TOP - 5, 1260, TOP + 2 * LINE - 6]
FOOTNOTE_BOX = [70, H - 296, 1730, H - 300 + LINE - 4]


def test_a_title_across_the_columns_is_read_across_before_them():
    p = plan(list_page(), [], angle=0.0, n_columns=2, across=[TITLE_BOX])
    names = [i.name for i in p.items]
    assert names[:2] == ["head", "c0s1"]
    span = p.items[1]
    assert span.box[0] <= 560 and span.box[2] >= 1240                 # the title whole
    assert TOP + 2 * LINE <= span.box[3] <= TOP + 3 * LEAD            # and no row of the list
    assert all(i.box[1] >= span.box[3] for i in p.items if i.column > 0)
    assert 0 not in p.disagreements


def test_a_footnote_across_the_columns_is_read_last():
    p = plan(list_page(title=False, footnote=True), [], angle=0.0, n_columns=2, across=[FOOTNOTE_BOX])
    last = p.items[-1]
    assert last.column == 0 and last.box[1] < H - 300 < H - 300 + LINE <= last.box[3]
    assert all(i.box[3] <= last.box[1] for i in p.items if i.column > 0)


def test_a_title_the_model_missed_is_a_disagreement_not_a_guess():
    im = list_page()
    ImageDraw.Draw(im).rectangle((860, TOP, 940, TOP + 2 * LINE), fill=0)   # type across the cut
    p = plan(im, [], angle=0.0, n_columns=2)
    assert not [i for i in p.items if i.column == 0 and i.kind == "text"]   # the ink decides nothing
    assert p.disagreements[0] == (0, 1)                                     # but says where to look


def test_a_box_in_the_running_head_is_the_heads():
    im = head_page()
    p = plan(im, [], angle=0.0, n_columns=2, across=[[290, 115, 1510, 120 + 2 * LINE + 4]])
    assert p.items[0].kind == "head" and p.items[0].box[3] >= 120 + 2 * LINE
    assert not [i for i in p.items if i.column == 0 and i.kind == "text"]


def test_a_rule_between_the_columns_is_not_type_across_them():
    p = plan(list_page(title=False), [], angle=0.0, n_columns=2)
    assert not [i for i in p.items if i.column == 0 and i.kind == "text"]
    assert 0 not in p.disagreements


# ── the running head: the first line of type, and nothing else ──────────────

def head_page(tint=0, edge=False, rule=True, dark_edge=False, shade=False):
    """A running head with a rule under it, then rows set closer to the head
    than to each other — where "the largest gap near the top" falls AFTER the
    first row.  `tint` greys the paper (a toned scan); `edge` darkens a faint
    band along the image's top (the scan's edge); `dark_edge` a dark one, as
    dark as Anthon's (leaf 401: 14% ink in rows 0-29); `shade` lays mottled
    grey bands across the margin below the edge, darker than the ink threshold
    but nowhere black — EB1911 vol 28's tinted tops and show-through (p487)."""
    im = Image.new("L", (W, H), 255 - tint)
    d = ImageDraw.Draw(im)
    if shade:
        rng = np.random.default_rng(13)
        for y0, y1 in ((45, 70), (80, 105)):
            for _ in range(5000):
                x, y = int(rng.integers(0, W)), int(rng.integers(y0, y1))
                d.point((x, y), fill=INK - 30)
    if dark_edge:
        rng = np.random.default_rng(12)
        for _ in range(8000):
            x, y = int(rng.integers(0, W)), int(rng.integers(0, 30))
            d.point((x, y), fill=0)
    if edge:
        rng = np.random.default_rng(11)
        for _ in range(900):                                      # speckle: ink, but faint
            x, y = int(rng.integers(0, W)), int(rng.integers(0, 30))
            d.point((x, y), fill=0)
    d.rectangle((300, 120, 1500, 120 + 2 * LINE), fill=0)          # the running head
    if rule:
        d.rectangle((200, 190, 1600, 194), fill=0)                 # its rule
    for y in range(225, H - 120, 70):                              # rows, 70 apart
        d.rectangle((60, y, 860, y + 30), fill=0)
        d.rectangle((940, y, 1740, y + 30), fill=0)
    return im


def _head(im):
    return plan(im, [], angle=0.0).items[0]


def test_the_head_is_the_first_line_even_when_the_widest_gap_follows_the_first_row():
    h = _head(head_page())
    assert h.kind == "head" and h.box[1] <= 120 and 194 <= h.box[3] <= 225


def test_a_toned_scan_has_the_same_head():
    h = _head(head_page(tint=60))
    assert 194 <= h.box[3] <= 225


def test_the_scans_edge_is_not_the_head():
    h = _head(head_page(edge=True))
    assert 194 <= h.box[3] <= 225


def test_a_dark_edge_touching_the_images_top_is_not_the_head():
    h = _head(head_page(dark_edge=True))
    assert 194 <= h.box[3] <= 225, h.box


def test_a_shaded_margin_above_the_head_is_paper_not_the_head():
    h = _head(head_page(shade=True))
    assert 194 <= h.box[3] <= 225, h.box


def test_without_a_rule_the_head_ends_before_the_first_row():
    h = _head(head_page(rule=False))
    assert 120 + 2 * LINE <= h.box[3] <= 225


def _column_starts(im, n=2):
    starts = {}
    for it in plan(im, [], angle=0.0, n_columns=n).items:
        if it.column > 0 and it.column not in starts:
            starts[it.column] = it.box[1]
    return starts


def test_a_curled_page_begins_each_column_under_its_own_piece_of_the_head():
    # the head on the left set as low as the right column's first row (Century
    # vol. 8 p. 6514): no one line parts them, and the right column's first
    # row went into the head
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((300, 130, 560, 130 + LINE), fill=0)               # left piece, 20 px low
    d.rectangle((1200, 110, 1460, 110 + LINE), fill=0)             # right piece
    for y in range(185, H - 120, 70):                              # (solid rows, spaced as
        d.rectangle((60, y, 860, y + 30), fill=0)                  # type's ink is, under the
    for y in range(145, H - 120, 70):                              # binding-shadow share)
        d.rectangle((940, y, 1740, y + 30), fill=0)                # the right's first: level with the left piece
    starts = _column_starts(im)
    assert 130 + LINE <= starts[1] <= 185, starts
    assert 110 + LINE <= starts[2] <= 145, starts


def two_column_head(marks=()):
    """Two columns, each with its own piece of the running head at row 110
    (`LINE` tall), type from row 185; `marks` are (box, grey) drawn on top."""
    im = Image.new("L", (W, H), 235)
    d = ImageDraw.Draw(im)
    d.rectangle((300, 110, 560, 110 + LINE), fill=0)
    d.rectangle((1200, 110, 1460, 110 + LINE), fill=0)
    for x0, x1 in ((60, 860), (940, 1740)):
        for y in range(185, H - 120, 70):
            d.rectangle((x0, y, x1, y + 30), fill=0)
    for box, grey in marks:
        d.rectangle(box, fill=grey)
    return im


def _under_the_head(starts):
    return all(110 + LINE <= y <= 185 for y in starts.values())


def test_a_shade_run_in_from_the_scans_side_is_not_the_head():
    # a grey corner, from the image's edge over the head's rows, passed for
    # the left column's piece; the head was cut above the printed one (Anthon
    # leaf 39); so with a dark rim along the edge parting it (leaf 45)
    starts = _column_starts(two_column_head([((0, 0, 110, 160), 120)]))
    assert _under_the_head(starts), starts
    rimmed = two_column_head([((0, 0, 110, 160), 120), ((0, 0, 14, H), 60), ((15, 0, 22, H), 235)])
    assert _under_the_head(_column_starts(rimmed)), _column_starts(rimmed)


def test_a_shade_lying_on_the_type_takes_no_line_with_it():
    # run in from the side across the first letters of the lines, the shade
    # took their ink as the scan's edge, and the head the column's first line
    starts = _column_starts(two_column_head([((0, 0, 200, 200), 140)]))
    assert _under_the_head(starts), starts


def test_a_smudge_above_one_column_does_not_set_the_head():
    # a smudge a third of the head's height over the left column put the head
    # above the right column's piece, and that column read it as its first
    # line (Anthon leaf 45)
    starts = _column_starts(two_column_head([((700, 40, 740, 47), 0)]))
    assert _under_the_head(starts), starts


def test_a_stain_run_into_a_piece_of_the_head_ends_where_the_head_does():
    # a stain from above joined to the right column's piece: the column took
    # the stain's top for its first line (Anthon leaves 50-51)
    starts = _column_starts(two_column_head([((1250, 10, 1330, 115), 110)]))
    assert _under_the_head(starts), starts


def test_a_speck_above_the_head_is_not_a_column_s_piece_of_it():
    # dust over one column passed for its piece of the running head, and the
    # head itself went into the column (EB1911 vol. 26 p. 589)
    im = head_page()
    ImageDraw.Draw(im).rectangle((1300, 60, 1308, 68), fill=0)
    starts = _column_starts(im)
    assert all(194 <= y <= 225 for y in starts.values()), starts


def test_a_dark_edge_from_the_images_second_row_is_not_the_head():
    # the scan's corner edge began at row 1, not 0, and passed for type
    # (Anthon leaf 276)
    im = head_page(dark_edge=True)
    ImageDraw.Draw(im).line((0, 0, W, 0), fill=255)
    h = _head(im)
    assert 194 <= h.box[3] <= 225, h.box


def _dots(d, box, share, seed, grey=0):
    rng = np.random.default_rng(seed)
    x0, y0, x1, y1 = box
    for _ in range(int(share * (x1 - x0) * (y1 - y0))):
        d.point((int(rng.integers(x0, x1)), int(rng.integers(y0, y1))), fill=grey)


def test_a_band_of_scattered_dots_over_a_column_is_not_a_word():
    # a shade a line tall, wide as a word but its ink scattered, was the
    # column's piece of the head (Anthon leaves 170, 180)
    im = two_column_head()
    _dots(ImageDraw.Draw(im), (60, 60, 860, 82), 0.08, 21)
    starts = _column_starts(im)
    assert _under_the_head(starts), starts


def test_the_lines_under_an_ornament_are_not_the_head():
    # a lace ornament across a letter's first page, in the head's place, type
    # below it: the first lines of type agreed across the columns and set the
    # head's level, five lines went into it (Century vol. 1 p. 433).  Lace,
    # not a grid: a grid's strokes across the page are rules.
    im = Image.new("L", (W, H), 235)
    d = ImageDraw.Draw(im)
    rng = np.random.default_rng(23)
    for _ in range(9000):
        x, y = int(rng.integers(60, 1730)), int(rng.integers(110, 372))
        d.line((x, y, x + int(rng.integers(-8, 9)), y + int(rng.integers(-8, 9))), fill=0, width=2)
    for x0, x1 in ((60, 860), (940, 1740)):
        for y in range(450, H - 120, 70):
            d.rectangle((x0, y, x1, y + 30), fill=0)
    starts = _column_starts(im)
    assert all(y <= 450 for y in starts.values()), starts


def test_a_shade_in_the_margin_beside_the_text_is_not_the_head():
    # a shade toward the page's edge, past the column's text, dense and wide
    # as a word and higher than the head, set the head's level (Anthon leaves
    # 170, 300: the text ending at x 2514, the band at 2716)
    im = Image.new("L", (W, H), 235)
    d = ImageDraw.Draw(im)
    d.rectangle((300, 110, 560, 110 + LINE), fill=0)
    d.rectangle((1100, 110, 1360, 110 + LINE), fill=0)
    for x0, x1 in ((60, 860), (940, 1500)):
        for y in range(185, H - 120, 70):
            d.rectangle((x0, y, x1, y + 30), fill=0)
    _dots(d, (1560, 50, 1780, 85), 0.5, 22, grey=90)
    starts = _column_starts(im)
    assert _under_the_head(starts), starts


def test_a_dash_as_tall_as_type_over_one_column_does_not_set_the_head():
    # a dash over the left column, solid and a line tall, was its first piece
    # and set the head's level 80 px above the right column's head, which went
    # into that column (Anthon leaves 181, 275)
    starts = _column_starts(two_column_head([((300, 30, 560, 30 + LINE), 0)]))
    assert _under_the_head(starts), starts


def test_specks_stacked_over_a_column_are_not_its_piece():
    # specks at 69-75 and 86-95 over one column, the head from 131 (Anthon
    # leaf 253): under the first the column found the second, not the head
    starts = _column_starts(two_column_head([((400, 50, 407, 56), 0), ((420, 70, 428, 79), 0)]))
    assert _under_the_head(starts), starts


def test_a_speck_run_down_into_the_piece_does_not_lift_the_head():
    # a speck joined to the headword by a stroke: the piece measured from the
    # speck's top, three heads tall, and the column began in the head (Anthon
    # leaf 330: 59-167 against a 48 px head)
    starts = _column_starts(two_column_head([((395, 55, 415, 65), 0), ((404, 65, 406, 110), 0)]))
    assert _under_the_head(starts), starts


def test_specks_under_a_headword_leave_it_its_white():
    # specks close under the headword ended its white early at the faint
    # threshold, and the head had no white of its own (Anthon leaf 419)
    marks = [((x, 110 + LINE + 4, x + 2, 110 + LINE + 6), 0) for x in range(1210, 1460, 30)]
    starts = _column_starts(two_column_head(marks))
    assert _under_the_head(starts), starts


def test_a_page_number_printed_broken_is_cut_under_both_halves():
    # a page number in two at the high threshold, its halves 6 px apart: the
    # cut went through it, its lower half read into the column (Century
    # vol. 7 p. 5335, and vol. 1 pp. 3-775)
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((200, 110, 420, 110 + LINE), fill=0)                # headword
    d.rectangle((860, 110, 940, 118), fill=0)                       # page number,
    d.rectangle((860, 124, 940, 110 + LINE), fill=0)                # in two
    d.rectangle((1380, 110, 1600, 110 + LINE), fill=0)              # headword
    for x0, x1 in COLS:
        for y in range(185, H - 120, 70):
            d.rectangle((x0, y, x1, y + 30), fill=0)
    starts = _column_starts(im, n=3)
    assert _under_the_head(starts), starts


def test_figures_located_twice_are_one_figure():
    # four rings located one by one, each refined to the whole row (EB1911
    # vol 22 p706): one figure, no copy cutting the column into nonsense
    from wikikit.scan.cut import _distinct
    row = [100, 200, 900, 380]
    figs = [{"box": list(row), "caption": None, "inset": False} for _ in range(4)]
    figs.append({"box": [120, 700, 300, 860], "caption": None, "inset": True})
    out = _distinct(figs)
    assert [f["box"] for f in out] == [row, [120, 700, 300, 860]]




def test_a_figure_drawn_a_little_past_the_gutter_stays_in_its_column():
    # EB1911 vol 24 p1051: a column-2 figure whose box crosses the gutter by a
    # few dozen pixels is column 2's — not a band across the page
    from wikikit.scan.cut import spans_columns
    cols = [(60, 860), (940, 1740)]
    assert not spans_columns([890, 300, 1700, 900], cols)          # 50 px over: column 2's
    assert spans_columns([100, 300, 1700, 900], cols)              # across both: a band
    assert not spans_columns([100, 300, 820, 900], cols)           # column 1's


def test_a_figure_across_the_columns_mid_page_has_columns_above_and_below():
    # two columns of type, a figure across both in the middle of the page
    # (Anthon's family tree, leaf 1450): read the columns above, the figure,
    # then the columns below — never a column running through the figure
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.rectangle((60, 60, 400, 60 + LINE), fill=0)                       # the running head
    fig = (100, 1000, 1700, 1500)
    for x0, x1 in ((60, 860), (940, 1740)):
        for y in list(range(TOP, 900, LEAD)) + list(range(1600, H - 120, LEAD)):
            d.rectangle((x0, y, x1, y + LINE), fill=0)
    d.rectangle(fig, outline=0, width=6)
    d.line((300, 1100, 1500, 1400), fill=0, width=6)
    located = [{"box": [100, 1000, 1700, 1500], "caption": None, "inset": False}]
    p = plan(im, located, angle=0.0, n_columns=2)
    figs = [i for i in p.items if i.kind == "figure"]
    assert len(figs) == 1 and figs[0].column == 0
    fy0, fy1 = figs[0].box[1], figs[0].box[3]
    assert fy0 <= 1000 and fy1 >= 1500 and figs[0].box[0] <= 100 and figs[0].box[2] >= 1700
    k = p.items.index(figs[0])
    band = p.items[k - 1]                                              # read across, the figure in it
    assert band.kind == "text" and band.column == 0
    assert band.box[1] <= 1000 and band.box[3] >= 1500
    before, after = p.items[1:k - 1], p.items[k + 1:]
    assert {i.column for i in before} == {1, 2} and all(i.box[3] <= band.box[1] for i in before)
    assert {i.column for i in after} == {1, 2} and all(i.box[1] >= band.box[3] for i in after)
    assert len({i.name for i in p.items}) == len(p.items)            # every item named once


def test_no_strip_is_cut_between_a_fraction_and_its_bar():
    # eight lines of type, a display fraction (numerator, a thin bar,
    # denominator, white between each), then more type; at this height the
    # last white band that fits is the one above the bar (ALGEBRAIC FORMS)
    from wikikit.scan.cut import strips
    d = np.zeros((700, 500), dtype=bool)
    for y in range(0, 8 * LEAD, LEAD):
        d[y:y + LINE, 20:480] = True
    d[260:280, 190:310] = True          # numerator
    d[286:289, 150:350] = True          # the bar
    d[295:315, 190:310] = True          # denominator
    for y in range(330, 650, LEAD):
        d[y:y + LINE, 20:480] = True
    cuts = [e for _, e in strips(d, 0, 700, 0, 500, max_h=290)][:-1]
    assert cuts and not any(260 <= c <= 315 for c in cuts), cuts


def test_a_drawing_in_the_gutter_does_not_move_it():
    # EB1911 vol 24 p1052: a column-1 drawing reaching past the gutter, the
    # text of column 2 set beside it; the gutter stays where the type parts
    im = page(figures=[(300, 900, 690, 1700)])
    located = [{"box": [300, 900, 690, 1700], "caption": None, "inset": True}]
    plain = sorted({(i.box[0], i.box[2]) for i in plan(page(), [], angle=0.0).items if i.column > 0})
    p = plan(im, located, angle=0.0)
    assert sorted({(i.box[0], i.box[2]) for i in p.items if i.column > 0 and i.kind == "text"}) == plain


def test_a_page_with_something_across_its_gutter_says_why():
    seen = [{"kind": "illustration", "where": "top", "detail": "Fig. 3 reaches into column 1"}]
    assert plan(page(), [], angle=0.0).crossing == []
    assert plan(page(), [], angle=0.0, gutter=seen).crossing == [
        "across the gutter: illustration (top): Fig. 3 reaches into column 1"]


def test_figures_side_by_side_are_read_left_to_right():
    from wikikit.scan.cut import reading_order
    right_higher = {"box": (1671, 2341, 2200, 2568)}           # vol 21 p. 508: Fig. 26
    left = {"box": (1221, 2348, 1638, 2544)}                    # Fig. 25
    below = {"box": (1221, 2700, 1638, 2900)}
    assert reading_order([right_higher, below, left], key=lambda f: f["box"]) == [left, right_higher, below]


def test_type_beside_a_figure_says_which_side_it_stands_on():
    from wikikit.scan.cut import inset_side
    dark = np.zeros((1000, 1100), dtype=bool)
    column = (0, 0, 1100, 1000)
    fig = (20, 200, 400, 800)
    for y in range(100, 900, 32):                 # lines of type, right of the figure
        dark[y:y + 14, 440:1090] = True
    dark[200:800, 20:400] = True
    assert inset_side(dark, column, fig) == "left"
    assert inset_side(dark[:, ::-1], column, (700, 200, 1080, 800)) == "right"


def test_a_figure_alone_across_its_lines_is_not_inset():
    # a narrow figure set centred, white each side (SOUND p. 454's Fig. 36),
    # and the drawing running past its box into a sliver (vol 24 p. 978's
    # Fig. 114 stem, 0.14 of the column): no type beside either
    from wikikit.scan.cut import inset_side
    dark = np.zeros((1000, 1100), dtype=bool)
    column = (0, 0, 1100, 1000)
    dark[200:800, 350:750] = True
    assert inset_side(dark, column, (350, 200, 750, 800)) is None
    dark[:] = False
    dark[200:800, 20:950] = True                  # the drawing: wider than its box
    assert inset_side(dark, column, (20, 200, 800, 800)) is None


def boxes(p):
    return [(i.kind, i.name, i.column, i.box) for i in p.items]


def test_dark_paper_is_cut_as_white_paper_is():
    # a gathering of the Anthon on brown paper, bare paper as dark as INK
    # itself (leaf 1026 had no head, and its gutter 270 px into column 2)
    white = page()
    grey = np.asarray(white).astype(float)
    grain = np.random.default_rng(515).normal(0, 3, grey.shape)
    brown = np.clip(grey / 255 * 105 + 40 + grain, 0, 255)            # type 40, paper 145
    brown = Image.fromarray(brown.astype(np.uint8))
    assert (np.asarray(brown) < INK).mean() > 0.6                     # the paper is "ink"
    a, b = plan(white, [], angle=0.0), plan(brown, [], angle=0.0)
    assert [i[:3] for i in boxes(a)] == [i[:3] for i in boxes(b)]
    for i, j in zip(a.items, b.items):
        assert max(abs(m - n) for m, n in zip(i.box, j.box)) <= 6, (i, j)


def test_light_paper_is_measured_as_scanned():
    from wikikit.scan.cut import PAPER, levels
    grey = np.minimum(np.asarray(page()), PAPER + 5)
    assert (levels(Image.fromarray(grey)) == grey).all()


def test_a_woodcut_is_not_dark_paper():
    # a block filled with ink, wider than any line: it stays ink
    from wikikit.scan.cut import levels
    im = page(figures=[(100, 900, 560, 1300)])
    ImageDraw.Draw(im).rectangle((140, 940, 260, 1060), fill=60)
    assert (levels(im)[945:1055, 145:255] < INK).all()


def test_a_column_whose_lines_rise_is_still_cut_between_them():
    # lines curling up 8 px over the last fifth of the column: no row is
    # white, and none under 2% (Anthon leaves 274, 1018, 1024: a column
    # never cut, and never read)
    from wikikit.scan.cut import strips
    d = np.zeros((2400, 1000), dtype=bool)
    rng = np.random.default_rng(274)
    rise = [0] * 16 + [4, 8, 12, 16]
    for y in range(20, 2360, LEAD):
        for k, up in enumerate(rise):                                 # twentieths of the width
            x = k * 50 + np.nonzero(rng.random(50) < 0.6)[0]
            d[y - up:y - up + LINE, x] = True
    ink = d.sum(axis=1)
    assert ink[40:2300].min() > 20
    out = strips(d, 0, 2400, 0, 1000, max_h=500)
    assert max(e - s for s, e in out) <= 500
    for _, e in out[:-1]:                                             # between lines, where they are level
        assert not d[e, :800].any(), e


def ruled(lean):
    """Two columns, a printed rule between them `lean` px further right at
    the head of the page than at its foot, the type following it."""
    im = Image.new("L", (1300, 2400), 235)
    d = ImageDraw.Draw(im)
    rng = np.random.default_rng(91)
    at = lambda y: 650 + round(lean * (0.5 - y / 2400))               # noqa: E731
    for y in range(TOP, 2280, LEAD):
        for x0, x1 in ((60, at(y) - 20), (at(y) + 20, 1240)):
            wx = x0
            while wx < x1:
                ww = int(rng.integers(25, 90))
                d.rectangle((wx, y, x1 if x1 - wx - ww < 40 else wx + ww, y + LINE), fill=0)
                wx = x1 if x1 - wx - ww < 40 else wx + ww + int(rng.integers(8, 16))
    d.line((at(TOP - 10), TOP - 10, at(2300), 2300), fill=0, width=3)
    d.rectangle((200, 60, 400, 60 + LINE), fill=0)
    d.rectangle((850, 60, 1050, 60 + LINE), fill=0)
    return im, at


def test_a_strip_follows_a_leaning_rule():
    # Anthon leaf 91: the rule 45 px right of the cut at the page's head, and
    # the last letters of column 1's lines cut off
    im, at = ruled(70)
    text = [i.box for i in plan(im, [], angle=0.0, n_columns=2, max_h=500).items if i.kind == "text"]
    first = [b for b in text if b[0] < 300]
    second = [b for b in text if b[0] >= 300]
    assert len(first) > 3 and len(second) > 3
    for x0, y0, x1, y1 in first:                                      # its own line ends, not the other's beginnings
        assert at(y0) - 20 < x1 < at(y1) + 20, (x1, at(y0), at(y1))
    for x0, y0, x1, y1 in second:
        assert at(y0) - 20 < x0 < at(y1) + 20, (x0, at(y0), at(y1))


def test_without_a_rule_the_column_cut_stands():
    from wikikit.scan.cut import _along_the_rule
    p = plan(page(), [], angle=0.0)
    assert _along_the_rule(dark(page()), p.items, 0, W) == p.items


def test_the_side_of_a_picture_is_not_a_rule():
    # the Century prints no rule: a picture's upright edge near the gutter,
    # a fifth of the page tall, moved the column's edge into the type
    im = page()
    ImageDraw.Draw(im).rectangle((575, 900, 580, 1400), fill=0)
    plain = {(i.name[:2], i.box[0], i.box[2]) for i in plan(page(), [], angle=0.0).items if i.column > 0}
    assert {(i.name[:2], i.box[0], i.box[2]) for i in plan(im, [], angle=0.0).items if i.column > 0} == plain


def test_a_page_the_book_divides_is_cut_there_and_nowhere_else():
    # three ruled tables, each taller than a strip (Anthon leaves 1463-1468)
    im = Image.new("L", (1200, 4300), 235)
    d = ImageDraw.Draw(im)
    d.rectangle((450, 60, 750, 90), fill=30)
    for y0 in (200, 1600, 3000):
        d.rectangle((100, y0, 1100, y0 + 1250), outline=20, width=8)
        for y in range(y0 + 60, y0 + 1200, 60):
            d.rectangle((160, y, 1040, y + 24), fill=30)
    p = plan(im, [], angle=0.0, n_columns=1, cuts=(150, 1530, 2930))
    assert [(it.name, it.kind) for it in p.items] == [("head", "head"), ("c1s1", "text"), ("c1s2", "text"), ("c1s3", "text")]
    assert [it.box[1] for it in p.items[1:]] == [150, 1530, 2930]
    assert p.items[0].box[1::2] == (0, 150) and p.items[-1].box[3] == 4300      # nothing at the edges is lost
