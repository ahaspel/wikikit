"""A scanned page as reading-order items: the running head, any type set across
the columns above them, then each column top to bottom — read whole, or in
strips cut only in the white space between lines — then any type across below
them.  Figures are READ where they stand, inside the column or strip that holds
them, and each follows that item as the crop the page shows: nothing is cut
out of what the model reads (`_column_items`).

Pure pixels: no model is called here.  Where the figures are, and the type set
across the columns, is decided before (`wikikit.scan.figures`, a vision model)
and passed in.  The ink's own figure detector (`ink_figures`) is kept only as
a second opinion: it sees heavy woodcuts and misses light line engravings, so
where it and the model disagree is a place to look, never an answer
(`Plan.disagreements`).

Whole columns or strips is the book's to declare (`layout.PageLayout`): a
column read whole arrives scaled to what the model accepts — an EB1911 column,
1100 x 2940, at about 0.87 (Opus 5.5, 2026-10-11: five columns read, nothing
lost) — but a dictionary's small type, a double dot under a vowel, wants the
native resolution a strip of at most `max_h` rows keeps.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
from PIL import Image

#: A pixel darker than this (0-255) is ink.
INK = 150
#: Strips are at most this many rows: near native resolution for the model.
MAX_H = 1100
#: Two figures share at least this much of the shorter one's height: they
#: stand side by side, read left to right (`reading_order`).
SIDE_BY_SIDE = 0.5


@dataclass(frozen=True)
class Item:
    """One reading-order piece of a page: `kind` is "head", "text" or "figure"
    (the crop shown for a figure the text item before it marks); `box` is
    (x0, y0, x1, y1) on the deskewed page; `name` is stable within the page
    ("head", "c1s3" — column 1 strip 3 —, "c2f1" — column 2 figure 1).
    Pages cut before figures were read in place also hold "caption" items
    ("c2c1"), read on their own; they assemble as they always did."""
    kind: str
    box: tuple[int, int, int, int]
    column: int
    name: str


@dataclass
class Plan:
    """A cut page: the deskew applied, the items in reading order, and where the
    model and the ink disagreed (column -> (model, ink) counts): figures in a
    column; for column 0, blocks set across the columns against the columns'
    edge lines the ink sees crossing a cut (`_crossing_edges`).  `crossing`:
    why the page is not set purely in columns, or empty (`_crossing`)."""
    angle: float
    items: list[Item]
    disagreements: dict[int, tuple[int, int]] = field(default_factory=dict)
    crossing: list[str] = field(default_factory=list)


def runs(mask) -> list[tuple[int, int]]:
    """(start, end) of each run of True in a 1-D boolean array."""
    m = np.concatenate([[False], np.asarray(mask, bool), [False]]).astype(int)
    d = np.diff(m)
    return [(int(s), int(e)) for s, e in zip(np.where(d == 1)[0], np.where(d == -1)[0])]


#: `INK` is a grey for type on paper no darker than this: below it, a page's
#: paper is lifted to it before any ink is measured (`levels`).
PAPER = 175
#: … by at most this much: a scan's black rim is no paper.
PAPER_LIFT = 1.5
#: The paper is measured in blocks, this many down the page (about two lines
#: of type each), as the grey this share of the block's pixels are darker
#: than, and taken as the lightest within `PAPER_REACH` blocks: a block a
#: woodcut or the scan's rim fills shows none of its own.
PAPER_BLOCKS, PAPER_SHARE, PAPER_REACH = 70, 75, 2


def levels(img: Image.Image) -> np.ndarray:
    """The page's greys, as every measure of its ink takes them: as scanned,
    but where the paper is darker than `PAPER`, lifted so that it is not.

    Three gatherings of the Anthon are on browner paper (leaves 515-530,
    867-882, 1011-1026: grey 136-163, every other leaf's 165 and up), as dark
    as `INK` itself: half the bare paper was ink, no white parted the lines,
    and the running head, the gutter and the strips were all looked for in it
    together (leaf 1026: the gutter 270 px into column 2; leaves 1018, 1024: a
    column never cut).  Local, as a page browns toward its edges."""
    grey = np.asarray(img.convert("L"))
    h, w = grey.shape
    size = max(4, h // PAPER_BLOCKS)
    down, across = h // size, w // size
    if down < 3 or across < 3:
        return grey
    step = max(1, size // 16)
    blocks = grey[:down * size, :across * size][::step, ::step]
    n = len(range(0, size, step))
    if blocks.shape != (down * n, across * n):          # a step that does not divide the block
        blocks, n = grey[:down * size, :across * size], size
    paper = np.percentile(blocks.reshape(down, n, across, n), PAPER_SHARE, axis=(1, 3))
    view = np.lib.stride_tricks.sliding_window_view
    side = 2 * PAPER_REACH + 1
    paper = view(np.pad(paper, PAPER_REACH, mode="edge"), (side, side)).max(axis=(2, 3))
    paper = view(np.pad(paper, 1, mode="edge"), (3, 3)).mean(axis=(2, 3))
    if (paper >= PAPER).all():
        return grey
    lift = np.clip(PAPER / np.maximum(paper, 1), 1, PAPER_LIFT).astype(np.float32)
    lift = np.asarray(Image.fromarray(lift).resize((w, h), Image.BILINEAR))
    return np.minimum(grey * lift, 255).astype(np.uint8)


def skew_angle(img: Image.Image) -> float:
    """Degrees to rotate so text lines run level: the angle whose horizontal
    ink profile is sharpest (highest variance), on a reduced copy."""
    small = img.convert("L").copy()
    small.thumbnail((800, 1200))
    small = Image.fromarray(levels(small))
    best, angle = -1.0, 0.0
    for a in np.arange(-1.5, 1.51, 0.05):
        rot = np.asarray(small.rotate(a, resample=Image.BILINEAR, fillcolor=255)) < INK
        v = rot.sum(axis=1).var()
        if v > best:
            best, angle = v, float(a)
    return round(angle, 2)


def deskew(img: Image.Image, angle: float) -> Image.Image:
    """The page rotated level; white where the rotation exposes the corners."""
    if abs(angle) < 0.05:
        return img
    fill = 255 if img.mode == "L" else (255,) * len(img.getbands())
    return img.rotate(angle, resample=Image.BICUBIC, fillcolor=fill)


#: A page's interior: its edges (binding shadow, the leaf's darkened rim)
#: left out, as shares of its width and height on each side.
INTERIOR_SIDE, INTERIOR_END = 0.08, 0.06
#: A leaf without text has no row of its interior this share inked.  Measured
#: on all 1,267 Century scans on disk (2026-12-19): the 7 blank leaves (vol 1
#: leaves 907-909, vol 8 leaves 4-6, 8) at most 0.62%; the faintest printed
#: page, two lines of copyright notice (vol 10 leaf 10), 9.20%; a seal alone
#: (vol 9 leaf 14) 9.22%.  Edges in, the blanks reached 1.5% and the test
#: missed four of them.
BLANK_ROW_INK = 0.02


def without_text(level: Image.Image) -> bool:
    """A deskewed leaf with nothing printed on it: no row of its interior
    `BLANK_ROW_INK` inked.  Wikisource's "without text" (pagequality 0): no
    call is made for it, and nothing is cut."""
    dark = levels(level) < INK
    h, w = dark.shape
    inner = dark[int(h * INTERIOR_END):int(h * (1 - INTERIOR_END)),
                 int(w * INTERIOR_SIDE):int(w * (1 - INTERIOR_SIDE))]
    return bool((inner.sum(axis=1) <= inner.shape[1] * BLANK_ROW_INK).all())


def _body_rows(dark):
    per_row = dark.sum(axis=1)
    rows = np.where(per_row > dark.shape[1] * 0.004)[0]
    return int(rows.min()), int(rows.max()) + 1


#: Rows either side over which the paper's own floor of ink is the least found.
FLOOR_REACH = 50
#: A rule printed under a running head is no taller than this; a line of type
#: is (the DNB's small-capital list rows measure 28px and more).
RULE_HEIGHT = 15
#: Faint ink (less than this share of a row) beginning in this top fraction of
#: the image is the scan's edge or tint, not type: a running head, even one
#: cropped close, is darker (the faintest measured, 0.04, sits well below).
SCAN_EDGE = 0.01
EDGE_INK = 0.08
#: Type is black ink: its darkest pixels are darker than this (grey 18-64
#: measured, a running head as sparse as WAVE's "WAVE  425" included); a tinted
#: margin or the next leaf's type showing through is paper a shade darker
#: (111-140), with none — below black type; faint type's black is its own
#: (`black_mask`).  BLACK_SHARE is the least share of a band's ink that
#: is black for the band to be type: type's measured 0.08 and up, paper's 0.00.
BLACK = INK // 2
BLACK_SHARE = 0.02


def _head_split(dark, top, bottom, black):
    """Where the running head ends (`_head_line`), or `top` on a page with no
    separate running head."""
    found = _head_line(dark, top, bottom, black)
    return found[2] if found else top


#: Runs of inked rows this close are one line: a faint word's thin strokes
#: fall under the ink floor and part it (vol. 8 p. 6810: "wall", 1 px).  Not
#: much more: a line of small type can stand 6 px under a page number (vol. 1
#: p. 57).
LINE_GAP = 3
#: A row is inked when this share of its band, above the floor, is ink:
#: across a page, a running head fills more; over one column, a page number
#: of two digits fills under 1% (vol. 1 p. 57) and was no line at all.
HEAD_ROW_INK = 0.01
COLUMN_ROW_INK = 0.003
#: A rule is one unbroken stroke across at least this share of its band.
RULE_SPAN = 0.45
#: A word's ink fills at least this share of its inked columns' rows.
SOLID = 0.25


#: Ink this close to the image's side, and what runs on from it across gaps
#: under SIDE_GAP, is the scan's edge: no page prints type against its border
#: (`edge`, at the top).  Anthon leaf 39: a grey shade in the top corner, from
#: x 4 to ~100 over the head's rows, passed for ink and black (the faint
#: thresholds lift it), and taken for column 1's head the head was cut above
#: the printed one on 7 of 20 leaves (2026-12-21).
SIDE_EDGE, SIDE_GAP = 8, 16
#: A run in from the side reaching further than this share of the width has
#: met the type: the row is type's, left whole.  A shade toward the binding
#: lying on the first letters of a line, the line's ink went with it and the
#: head took the line (drawn: a shade 200 px in, over a column from 60);
#: the scan's edge reaches less (Anthon leaf 39's corner: ~100 px of 2716).
SIDE_REACH = 0.15


def _against_sides(mask, left: bool, right: bool) -> np.ndarray:
    """The ink in `mask` running in from its left edge (`left`) or its right
    (`right`): each row's run from within `SIDE_EDGE` of the side, gaps under
    `SIDE_GAP` bridged — in the rows where it ends within `SIDE_REACH`."""
    out = np.zeros_like(mask)
    for side, flip in ((left, False), (right, True)):
        if not side:
            continue
        m = mask[:, ::-1] if flip else mask
        bridged = np.lib.stride_tricks.sliding_window_view(
            np.pad(m, ((0, 0), (SIDE_GAP // 2, SIDE_GAP - SIDE_GAP // 2 - 1))), SIDE_GAP, axis=1).any(axis=2)
        bridged[:, :SIDE_EDGE] = True
        reach = np.logical_and.accumulate(bridged, axis=1)
        run = reach & m
        run[reach.sum(axis=1) > SIDE_REACH * m.shape[1]] = False
        out |= run[:, ::-1] if flip else run
    return out


def _head_line(dark, top, bottom, black, after=None, row_ink=HEAD_ROW_INK, wide=0,
               sides=(True, True)):
    """(first row, last row of its type, split, last row of the rules under
    it) of the running head, in page rows; None on a page with no separate
    running head.  `after`: a row the head is known
    to lie below — lines ending above it are passed over, and none is judged
    paper (a column whose head is printed fainter than any tint).  `wide`:
    how many times its height the head's ink must be wide (a speck of dust
    is no head).  `sides`: whether the band's left and right are the image's
    (ink run in from them is the scan's edge, `_against_sides`).

    The running head is the first line of type; the head ends in the white
    after it — after a rule printed under it, which goes with the head.

    Not "the largest gap near the top": under a running head set close to its
    page, the widest gap can follow the page's FIRST LINE, and a head read as
    a running head keeps nothing else — the line would be lost.  A line is
    ink above the paper's floor nearby (a tinted scan has ink in every row),
    at least 6 pixels tall (a speck is not a line); ink standing down most of
    the page (the binding's shadow) is no line's; and a band with no black in
    it is the paper — a tinted margin, the next leaf showing through (vol 28
    p487: WEIGHING MACHINES's head lost to the margin above it) — not type."""
    shadow = dark[top:bottom].mean(axis=0) > 0.5
    body = dark[top:bottom] & ~shadow
    # run in from the side through the shadow too: the leaf's dark rim, taken
    # as shadow, parted a corner's shade from the image's edge (Anthon leaf
    # 45: rim x 0-15, the shade from 16)
    body &= ~_against_sides(body | shadow, *sides)
    ink = body.sum(axis=1) / dark.shape[1]
    black_rows = (black[top:bottom] & ~shadow).sum(axis=1)
    ink_rows = body.sum(axis=1)
    window = np.lib.stride_tricks.sliding_window_view(np.pad(ink, FLOOR_REACH, mode="edge"),
                                                      2 * FLOOR_REACH + 1)
    joined: list[list[int]] = []
    for s, e in runs(ink > window.min(axis=1) + row_ink):
        if joined and s - joined[-1][1] <= LINE_GAP:
            joined[-1][1] = e
        else:
            joined.append([s, e])
    lines = [(s, e) for s, e in joined if e - s >= 6]

    def rule(line):                                # thinner than type, and one stroke across
        # Thin alone is no rule: small type measures 11-14 px above the
        # floor, and taken for rules under the head, the first lines of a
        # column went into it (vol. 8 p. 6514); so did a figure's top edge
        # beside the head (p. 6810).  A rule is one stroke; type is broken
        # between its letters.
        s, e = line
        if e - s > RULE_HEIGHT:
            return False
        stroke = max((x1 - x0 for r in range(s, e) for x0, x1 in runs(body[r])), default=0)
        return stroke >= RULE_SPAN * body.shape[1]

    def edge(line):                                # at the image's very top: the scan's edge
        s, e = line
        # Ink touching the image's first row is the scan's edge however dark
        # (Anthon leaf 401: 14%) — no page prints type against the border;
        # just below it, only a faint band is.
        # A row's grace: deskewed, the image's top is ragged, and the scan's
        # edge in a corner began at row 1 (Anthon leaf 276: joined to a dot
        # below it, rows 1-66, taken for column 2's piece and the head's level).
        return top + s < dark.shape[0] * SCAN_EDGE and (top + s <= 1 or ink[s:e].max() < EDGE_INK)

    # the band's own line of type, for `broad`: a short word with a descender
    # stands taller than its line ("big", 47 px wide over 33 rows, its lines
    # 22: Century vol. 1 p. 575), and measured by its own height was no word
    usual = float(np.median([e - s for s, e in lines])) if lines else 0.0

    def broad(line):                               # a word, not a speck, nor a shade
        s, e = line
        if not wide:
            return True
        inked = body[s:e].any(axis=0)
        n = int(inked.sum())
        # type is strokes, solid down its inked columns; a grey shade toward
        # the page's edge is a scatter, wide and tall enough for a word (Anthon
        # leaves 180, 276: fill 0.15 over 36 rows, the heads' 0.34-0.66) — taken
        # for a column's piece above the head, it set the head's level there.
        # A line's height only: an ornament over a letter's first page is lace,
        # far less solid, and passed over its column's first line of type set
        # the head's level and five lines went into it (Century vol. 1 p. 433).
        solid = e - s > 2 * (usual or e - s) or body[s:e].sum() >= SOLID * n * (e - s)
        return n >= wide * min(e - s, usual or e - s) and solid

    def paper(line):                               # a shade, not ink: tint, show-through
        s, e = line
        return black_rows[s:e].sum() < BLACK_SHARE * max(1, ink_rows[s:e].sum())

    # Paper is judged above the head only — a tint, the next leaf showing
    # through, before the first line of type.  Below the head any ink starts
    # the next line: type printed faint has as little black as a tint (vol. 8
    # p. 6288, column 1: 0.00-0.02), and passed over as paper it went into
    # the head.
    if after is None:
        head_at = next((k for k, ln in enumerate(lines)
                        if broad(ln) and not (rule(ln) or edge(ln) or paper(ln))), None)
    else:
        head_at = next((k for k, ln in enumerate(lines)
                        if top + ln[1] > after and broad(ln)
                        and not (rule(ln) or edge(ln))), None)
    lines = [ln for k, ln in enumerate(lines) if head_at is None or k >= head_at]
    first = 0 if head_at is not None else None
    if first is None or first + 1 >= len(lines):
        return None
    s_head, e_type = lines[first]
    e0, n = e_type, first + 1
    while n + 1 < len(lines) and rule(lines[n]):                 # the rules under the head
        e0, n = lines[n][1], n + 1
    nxt = lines[n][0]
    # a rule too thin to be a line (under 6 px) is the head's all the same
    e_rules = max([e for s, e in joined if e0 <= s < nxt and rule((s, e))], default=e0)
    return top + s_head, top + e_type, top + (e0 + nxt) // 2, top + e_rules


#: A column's first line is its piece of the running head when it starts
#: within this many heights of the highest column's piece: a page curled at
#: the top lowers one side by about one (vol. 8 p. 6288: 34 px for a 31 px
#: head); a column's first line of type stands a head and a gap below.
HEAD_CURL = 1.5
#: A column's piece of the running head is a word or a number: its ink at
#: least this many times as wide as it is tall (a speck of dust is not).  Not
#: a share of the page's line pitch: measured on a page of EB1911 vol. 24, the
#: pitch came out five lines (162 px) and the head itself fell short.
HEAD_WIDE = 1.5
#: A column's text: the x whose body rows are inked at least this share as
#: much as the column's fullest (its 90th percentile); its piece of the head is
#: looked for over that and TEXT_PAD of the column's width either side (a page
#: number set to the text's edge).
TEXT_ROWS = 0.25
TEXT_PAD = 0.02
TEXT_MIN = 0.6
#: Pieces each column offers for the head's rows, first down.
CANDIDATES = 3
#: Marks above the head a column's piece is looked for under, one after
#: another, before the column is taken to have none.
MARKS_ABOVE = 4


def _column_heads(ink, black, top, bottom, split, cols) -> list[int]:
    """Where the running head ends over each column: after the column's OWN
    piece of it — its headword, the page number — measured on the column
    alone, its type as `type_mask` finds it (a column printed fainter than
    `INK` shows no line at all).  One split across the page is a straight
    line, and a page is not always flat: curled at the top, its running head
    on one side stands as low as the first line of type on the other, and no
    straight line parts them (Century vol. 8 p. 6514); a figure at a column's
    head fills the rows beside the running head, and the page's split passed
    below the first lines of the columns beside it (p. 6810).

    Measured across the whole page, a head of one bold headword and two
    faint ones (p. 6514) was too thin a band of ink to be more than a rule,
    and the page's first line of type was taken for the head.

    A column's first line is its piece of the running head when it starts
    within `HEAD_CURL` heights of the highest piece; one starting below that
    is type — the column has no piece, and its type begins there.  A column
    whose piece is printed too faint to be told from a tint (p. 6810:
    "wall", no pixel black) is measured again below the other columns' head,
    where no tint lies.  `split`, the page's, where no column finds a head."""
    # the scan's edge, run in from the image's sides, is no column's ink —
    # judged on the whole width: a column ends where the text block does, and
    # a shade run in from the image's edge 18 px beyond it was the column's
    # "head" (Century vol. 2 p. 205)
    ink = ink & ~_against_sides(ink, True, True)
    pitch = _line_height(ink, split, bottom, cols[0][0], cols[-1][1])
    # Each column's piece is looked for over its own text — where the body
    # below inks a share of its rows — and a little beyond: not out in the
    # margin, where a shade toward the page's edge lies in blotches dense and
    # wide enough for a word, and the highest set the head's level (Anthon
    # leaves 170, 300: the column's text ending at x 2514, the band at 2716).
    # Inked how much is the column's own: a share of its fullest x's — the
    # Century's small type inks a tenth of the rows nowhere much (vol. 1
    # p. 37: column 3 came out 195 px of 727, and its first lines went into the
    # head).  A clip that leaves less than TEXT_MIN of the band is not trusted.
    measured = []
    for a, b in cols:
        share = ink[split:bottom, a:b].mean(axis=0)
        xs = np.nonzero(share >= TEXT_ROWS * np.percentile(share, 90))[0] if share.any() else []
        pad = int(TEXT_PAD * (b - a))
        clip = ((max(a, a + int(xs[0]) - pad), min(b, a + int(xs[-1]) + 1 + pad))
                if len(xs) else (a, b))
        measured.append(clip if clip[1] - clip[0] >= TEXT_MIN * (b - a) else (a, b))

    def ran_on(own):                             # no running head is two lines tall
        return own[1] - own[0] > 2 * pitch

    def measure(a, b, strict=None, **kw):
        # Measured at both thresholds, the piece that starts highest: a
        # column's thin page number shows only at the column's low one (vol. 1
        # p. 57); at that one, a shaded margin joins the head and passes for
        # paper (vol. 8 p. 6724: "lunule…" taken for the head), and the shade
        # toward a binding puts ink in every row and runs the head on down the
        # column (vol. 9 p. 1020: 103 to 3019) — as the page is measured,
        # neither.  A piece that runs on only if both do.
        # A speck is no piece of it: over one column, dust above the head
        # passed for one (EB1911 vol. 26 p. 589).  Measured again below the
        # others' head (`after`), where no dust above it lies, a piece printed
        # faint shows as scattered strokes, narrower than a word (vol. 8
        # p. 6810: "wall"), and is taken as it is.
        both = [o for o in (_head_line(ink[:, a:b], top, bottom, black[:, a:b], row_ink=r,
                                       wide=HEAD_WIDE if (strict if strict is not None
                                                          else "after" not in kw) else 0,
                                       sides=(False, False), **kw)
                            for r in (COLUMN_ROW_INK, HEAD_ROW_INK)) if o]
        kept = [o for o in both if not ran_on(o)] or both
        if not kept:
            return None
        # the same piece seen at both — the same rows, top and bottom: the
        # white under it is the longer one's (at the low threshold specks under
        # a headword end its white early, and the head had no white of its
        # own: Anthon leaf 419).  Not a reading run on into the next line, whose
        # white is after that line (Century vol. 1 p. 37: the cut under it).
        first = min(kept, key=lambda o: o[0])
        return max((o for o in kept if o[0] - first[0] <= LINE_GAP and abs(o[1] - first[1]) <= 2 * LINE_GAP),
                   key=lambda o: o[2])

    owns = [measure(a, b) for a, b in measured]
    found = [o for o in owns if o and not ran_on(o)] or [o for o in owns if o]
    if not found:
        return [split] * len(cols)
    # the head's height, as the columns' pieces measure it — the median: one
    # piece printed faint shows only its upper strokes as ink, and one run
    # into the faint lines under it measures them too (vol. 8 p. 6810,
    # column 1), which let column 2's first line pass for its piece — and no
    # more than a line of the page's type
    # — the tallest piece, as a faint one measures short (p. 6840: a page
    # number's 10 px of a 28 px head), but no more than twice the median
    # nor a line of the page's type
    # A running head lies on the same rows across the columns, a curl apart;
    # a mark lies over one.  Each column offers its first CANDIDATES pieces
    # (a mark's column, the head under the mark), and where two columns'
    # pieces share rows the head is the highest of those: a dash 37 px tall
    # over column 1 was its first piece, as tall as type and solid, and set
    # the head's level 80 px above column 2's head (Anthon leaves 181, 275).
    # Two pieces agree only if one has white under it as a head has, half a
    # line: a column's first line of type shares rows with the next column's,
    # and on a page whose head is over one column, it set the head's level and
    # the line went into it.  One is enough: a speck close under a headword
    # left it no white of its own (Anthon leaf 551, "GALLIA.").
    def clear(own):
        s, e, mid, _ = own
        return 2 * (mid - e) >= pitch / 2

    def share(o, q):
        return min(o[1], q[1]) - max(o[0], q[0]) >= min(o[1] - o[0], q[1] - q[0]) // 2

    offered = []
    for i, ((a, b), own) in enumerate(zip(measured, owns)):
        o = own
        for _ in range(CANDIDATES):
            if not o:
                break
            # none past a piece run on — an ornament, a figure, a stain over
            # the type: what lies under it is type, and the first lines agreed
            # across the columns under an ornament and set the head there (a
            # drawn ornament 70 px over the type; Century vol. 1 p. 433, 178)
            if ran_on(o):
                break
            offered.append((i, o))
            # the next, if it starts within two lines of this one's end: a
            # column's pieces are near its top; under an ornament across a
            # letter's first page, the first lines of type agreed across the
            # columns and set the head's level (Century vol. 1 p. 433: 182 rows
            # under it; a mark over the Anthon's head, 90 at most: leaf 181)
            nxt = measure(a, b, strict=True, after=o[1])
            o = nxt if nxt and nxt[0] - o[1] <= 2 * pitch else None
    agreed = [(i, o) for i, o in offered
              if any(j != i and share(o, q) and (clear(o) or clear(q)) for j, q in offered)]
    # the head is one level, the highest agreed: lower, lines of type agree as
    # well (Century vol. 2 p. 1047, its columns found wrong: a column's first
    # line agreed with the next band's second piece and set its head there)
    if agreed:
        highest = min((o for _, o in agreed), key=lambda o: o[0])
        agreed = [(i, o) for i, o in agreed if share(o, highest)]
    # a column with a piece among them has that for its own, not a mark above
    for i, o in reversed(agreed):
        owns[i] = o
    agreed = [o for _, o in agreed]
    heights = [e - s for s, e, *_ in (agreed or found)]
    tall = int(min(max(heights), 2 * np.median(heights), pitch))
    reach = HEAD_CURL * tall
    # The head stands where its highest piece does — of the pieces at least
    # half the head's height (`tall`): a head's letters are as tall as type,
    # and the junk over a column — a smudge, dust — is not.  Every piece
    # counted, a smudge 12 px tall above the head in one column put the head
    # over the other's real piece, and that column read the head as its first
    # line (Anthon leaves 39-57, 7 of 20).  Not the tallest piece, nor half
    # its height: a column's first two lines of type, run together, measured
    # 58 px against headwords of 18 and put the head under them (Century
    # vol. 1 p. 28, 35, 267, 476).
    ref = min(o for o in (agreed or found) if 2 * (o[1] - o[0]) >= tall)
    s0, ref_end = ref[:2]
    # A piece of the running head begins before that piece ends (a curl
    # lowers it a little more); the first line of type, a gap below.  Within
    # `reach` of its top alone, a column whose own piece went unseen had its
    # first two lines taken for it (vol. 8 p. 6253, 36 px under the others'
    # heads: the binding's shade beside "testimony").  Nor does a piece begin
    # more than `reach` above it: that is no piece of this head.
    ends = ref_end + tall // 2

    def piece(own):
        # A mark under half the head's height ending by the head's top is no
        # piece of it, however close above: a speck 6 px tall at rows 101-107,
        # the head's letters from 168, was column 1's piece and the column
        # began at it, the head read as its first line (Anthon leaves 93, 253).
        # Short within the head's rows it is a piece printed faint (p. 6840).
        speck = 2 * (own[1] - own[0]) < tall and own[1] <= s0 if own else False
        # Nor one starting half a head above it and taller than a line and a
        # half: that is a mark run down into the head (Anthon leaf 330: a speck
        # at 59 joined to "CAS", 59-167 against a 48 px head), and its rows are
        # not the head's — the head ends as the reference piece's does, below.
        joined = own[0] < s0 - tall // 2 and own[1] - own[0] > tall + tall // 2 if own else False
        return own and not speck and not joined and s0 - reach < own[0] < min(s0 + reach, ends)

    def under(own):
        # in the white under its piece of the head (and its rules), never
        # further than half a head below it: type fainter than its head may
        # show no line until far below, and halfway there was halfway into the
        # type (vol. 8 p. 6298, column 1: 67 px down, two lines).  Measured
        # from the piece's top by the head's height, not from its own last
        # row: a page number printed faint showed its top half, and the cut
        # went through it (vol. 1 p. 212).
        s, e, mid, ruled = own
        if e - s > 2 * tall:                     # ran on all the same: a head's height
            e = ruled = s + tall
        return min(mid, max(e + (e - s) // 2, s + tall + tall // 2, ruled + 2))

    out = []
    for (a, b), own in zip(measured, owns):
        if not piece(own):
            own = measure(a, b, after=s0 - reach)
            first = None
            for _ in range(MARKS_ABOVE):
                if not own:
                    break
                if piece(own) and (share(own, ref) or own[1] >= s0):
                    break
                if piece(own) and first is None:
                    first = own
                if own[1] >= s0:
                    break
                # a mark wholly above the head (a dot over the page number,
                # rows 82-89, the head from 136: Century vol. 1 p. 575): the
                # column's piece is measured again under it — and under the
                # next, if there is one (Anthon leaf 253: specks at 69-75 and
                # 86-95, the head from 131) — down to one on the head's rows:
                # a mark as tall as type within a curl above it passed for the
                # column's piece, its own judged paper (leaf 244: "ATI")
                own = measure(a, b, after=own[1])
            if first is not None and not (own and piece(own) and share(own, ref)):
                own = first                      # none on its rows: a curl's, above
        if piece(own) and 2 * (own[1] - own[0]) < tall and not clear(own):
            # a piece under half the head with no white of its own under it is
            # the top of one printed broken, and its white the gap inside it:
            # a page number in two at the high threshold, rows 94-100 and
            # 106-114, was cut at 103 (Century vol. 7 pp. 5335, 5322) — the
            # rest joined to it, if it begins within the head's height
            rest = measure(a, b, after=own[1])
            if rest and rest[0] < own[0] + tall:
                own = (own[0], *rest[1:])
        if piece(own):
            out.append(under(own))
        elif own and own[0] <= s0 and own[1] >= s0 + tall // 2:
            # ink from above run into the head's own rows: its piece of the
            # head joined to a stain over it (Anthon leaves 50-51, a brown
            # stain from row 58 into "ÆGYPTUS.") — the head ends there as the
            # tallest piece's does
            out.append(under(ref))
        else:                                    # no piece of the head: type from its first line
            out.append(min(split, own[0]) if own else split)
    return out


def _ink_across(dark, top, bottom, left, right):
    """The ink across the text block, column by column: smoothed, and its
    floor — the least ink near each point, so a hairline column rule is
    smoothed away into the blank beside it."""
    per_col = dark[top:bottom, left:right].sum(axis=0) / max(1, bottom - top)
    width = right - left
    k = max(3, width // 150)
    smooth = np.convolve(per_col, np.ones(k) / k, mode="same")
    win = max(5, width // 120)
    floor = np.array([smooth[max(0, i - win):i + win].min() for i in range(width)])
    return smooth, floor


#: A page of close type holds about this many lines; a run of inked rows
#: taller than so many of them is no line but many, joined.
PAGE_LINES, JOINED_LINES = 100, 4


def _lines_inked(dark, top, bottom, left, right):
    """For each pixel column of the text block, the share of its lines with
    any ink there.  A shadow down the page's edge inks every row and joins the
    lines into one, which has ink everywhere: no gutter showed, and the page
    was cut in equal parts through its columns (Century vol. 2 pp. 913, 920,
    928, 939, 988, 1011).  Joined lines are taken in pieces a line high."""
    block = dark[top:bottom, left:right]
    line = max(1, (bottom - top) // PAGE_LINES)
    lines = []
    for s, e in runs(block.sum(axis=1) > (right - left) * 0.003):
        joined = e - s > JOINED_LINES * line
        lines += [(y, min(e, y + line)) for y in range(s, e, line)] if joined else [(s, e)]
    if not lines:
        return np.zeros(right - left)
    return np.array([block[s:e].any(axis=0) for s, e in lines]).mean(axis=0)


#: A printed column rule runs down at least this share of the columns' height
#: unbroken; no letter, leader or justified line-end does.  Measured on the 147
#: DNB list pages (2026-10-03): rules, even broken ones, 0.20-1.00; pages
#: without a rule 0.05 at most; every cut this moved was checked by eye.
RULE_SHARE = 0.2


def _column_rule(dark, top, bottom, a, b) -> int | None:
    """The x of a printed column rule between `a` and `b`: the longest
    near-vertical run of ink (a 5px band follows a scan's slight tilt) if it
    runs down `RULE_SHARE` of the height; else None."""
    h = bottom - top
    if h <= 0 or b - a < 5:
        return None
    band = dark[top:bottom, a:b]
    best, at = 0, None
    for x in range(2, band.shape[1] - 2):
        col = band[:, x - 2:x + 3].any(axis=1)
        d = np.diff(np.concatenate(([0], col.astype(np.int8), [0])))
        s, e = np.where(d == 1)[0], np.where(d == -1)[0]
        run = int((e - s).max()) if len(s) else 0
        if run > best:
            best, at = run, a + x
    return at if best >= RULE_SHARE * h else None


#: The printed rule at a gutter is looked for this far either side of the
#: column cut, in pieces of the page this tall (a leaning rule is straight
#: enough within one: 45 px down a page of 4,500), and seen where it fills this
#: share of a piece's rows: about four lines of type never share a stem.
LEAN_REACH, LEAN_PIECE, LEAN_FILL = 60, 200, 0.85
#: It is a rule only if this share of the pieces show it, and at least so many,
#: on one line to within so many px (it curls a little): the upright edge of a
#: picture fills a piece or two as well, and is none (the Century prints no
#: rule; taken strip by strip, 70 of its 1,360 pages had a column's edge moved
#: up to 60 px into the type beside a picture).
LEAN_SHARE, LEAN_LEAST, LEAN_OFF = 0.6, 5, 12
#: What is left clear of the rule itself, either side.
LEAN_CLEAR = 4


def _rule_down(dark, x, top, bottom) -> list[tuple[int, int]]:
    """The printed column rule near the column cut at `x`, rows `top` to
    `bottom`: (y, its x there) down the page, or nothing where there is none."""
    a, b = max(0, x - LEAN_REACH), min(dark.shape[1], x + LEAN_REACH)
    pieces = (bottom - top) // LEAN_PIECE
    if pieces < LEAN_LEAST or b - a < 5:
        return []
    seen = []
    for y in range(top, top + pieces * LEAN_PIECE, LEAN_PIECE):
        band = dark[y:y + LEAN_PIECE, a:b]
        near = np.lib.stride_tricks.sliding_window_view(band, 5, axis=1).any(axis=2).mean(axis=0)
        if near.max() >= LEAN_FILL:
            seen.append((y + LEAN_PIECE // 2, a + 2 + int(np.mean(np.nonzero(near >= near.max() - 0.02)[0]))))
    best = []
    for i, (y0, x0) in enumerate(seen):
        for y1, x1 in seen[i + 1:]:
            on = [(y, at) for y, at in seen if abs(x0 + (x1 - x0) * (y - y0) / (y1 - y0) - at) <= LEAN_OFF]
            best = max(best, on, key=len)
    return best if len(best) >= max(LEAN_LEAST, LEAN_SHARE * pieces) else []


def _along_the_rule(dark, items, left, right) -> list[Item]:
    """The items, each strip's edge at a gutter moved to the rule beside it.
    A column is cut by one straight line down the page, and the printed rule
    leans: it stood 45 px right of the cut at the head of the Anthon's leaf
    91, and the last letter of column 1's lines was cut off (in about one page
    in fifteen some line's was, 2026-12-23).  Where the gutter has no rule, the
    straight cut stands."""
    text = [it.box for it in items if it.kind == "text" and it.column > 0]
    rules = {}
    for x in {x for box in text for x in (box[0], box[2]) if left < x < right}:
        beside = [box for box in text if x in (box[0], box[2])]
        rules[x] = _rule_down(dark, x, min(box[1] for box in beside), max(box[3] for box in beside))

    def reach(x, y0, y1):
        ys, xs = zip(*rules[x])
        at = [*np.interp((y0, y1), ys, xs), *(p for y, p in rules[x] if y0 < y < y1)]
        return int(min(at)) - LEAN_CLEAR, int(max(at)) + LEAN_CLEAR

    out = []
    for it in items:
        if it.kind == "text" and it.column > 0:
            x0, y0, x1, y1 = it.box
            if rules.get(x0):
                x0 = max(left, reach(x0, y0, y1)[0])
            if rules.get(x1):
                x1 = min(right, reach(x1, y0, y1)[1])
            it = replace(it, box=(x0, y0, x1, y1))
        out.append(it)
    return out


#: Two gutters stand a declared column's width apart to within this many
#: pixels (the Century's 745: 734-755 on 66 pages of vols. 1-8, 2026-12-25).
WIDTH_OFF = 24


def _spaced(free, windows, column_width: int) -> list[int]:
    """The blankest places for the gutters, one in each window, each
    `column_width` from the last to within `WIDTH_OFF`: chosen together, so
    the gutters that show place the one that does not."""
    cost, back = np.full(len(free), np.inf), []
    lo, hi = windows[0]
    cost[lo:hi] = free[lo:hi]
    for lo, hi in windows[1:]:
        now, frm = np.full(len(free), np.inf), np.zeros(len(free), int)
        for x in range(lo, hi):
            a, b = max(0, x - column_width - WIDTH_OFF), max(0, x - column_width + WIDTH_OFF + 1)
            if a < b and np.isfinite(cost[a:b]).any():
                frm[x] = a + int(np.argmin(cost[a:b]))
                now[x] = free[x] + cost[frm[x]]
        back.append(frm)
        cost = now
    if not np.isfinite(cost).any():
        return []
    cuts = [int(np.argmin(cost))]
    for frm in reversed(back):
        cuts.insert(0, int(frm[cuts[0]]))
    return cuts


def columns(dark, top, bottom, left, right, n_columns: int | None = None,
            column_width: int | None = None) -> list[tuple[int, int]]:
    """Columns from the ink: gutters are where the ink falls far below the
    page's typical density — relative, because skew and hanging headwords leave
    some ink in them.

    `n_columns`: how many columns the book says the page prints.  Then the
    gutters are not looked for everywhere but at the page's divisions — each the
    blankest place near where an equal division falls — because a table of
    short rows (a list of writers) leaves blanks inside a column, beside its dot
    leaders, that look to the ink like gutters.

    `column_width`: how wide the book says a column between two others is.  Then
    the gutters are looked for together, that far apart: a column printed so
    faint that its edge is lost is placed by the next one's (`_spaced`; Century
    vol. 8 pp. 6796, 6960, 7002, 7004: cut through column 1)."""
    width = right - left
    if n_columns == 1:
        return [(left, right)]
    smooth, floor = _ink_across(dark, top, bottom, left, right)
    if n_columns:
        # Not how MUCH ink, but how many lines have any: a column's leader dots
        # are sparse ink in every line, a gutter is white in almost every line.
        # A rule along the gutter, inked in every line but a few pixels wide,
        # is opened away (anything narrower than 7px goes: leader dots ALIGNED
        # line under line would go too — the DNB's are not; a book whose are
        # needs the rule told apart by the white beside it).  Then the share
        # is averaged: the blankest stretch, not the blankest pixel.
        share = _lines_inked(dark, top, bottom, left, right)
        view = np.lib.stride_tricks.sliding_window_view
        opened = view(np.pad(view(np.pad(share, 3, mode="edge"), 7).min(axis=1), 3, mode="edge"), 7).max(axis=1)
        win = max(5, width // 120)
        free = np.convolve(opened, np.ones(2 * win + 1) / (2 * win + 1), mode="same")
        # never past half a column: six narrow lists' gutters all slipped one
        # list over (Century vol. 8 leaves 852, 854)
        near = min(0.15, 0.5 / n_columns)
        windows = [(int(width * (i / n_columns - near)), int(width * (i / n_columns + near)))
                   for i in range(1, n_columns)]
        at = _spaced(free, windows, column_width) if column_width and n_columns > 2 else []
        cuts = []
        for i, (lo, hi) in enumerate(windows, 1):
            if at:                             # the middle of the white it lies in
                lo, hi = max(lo, at[i - 1] - WIDTH_OFF), min(hi, at[i - 1] + WIDTH_OFF + 1)
            # looked for where the gutter is: the shadow of the binding, a
            # column's width away, runs down the page like a rule (Century
            # vol. 8 leaves 852-858)
            rx = _column_rule(dark, top, bottom, left + lo, left + hi)
            if rx is not None:                 # the book drew the division: cut on it
                cuts.append(rx)
                continue
            white = free[lo:hi]
            s, e = min((r for r in runs(white <= white.min() + 0.01)),
                       key=lambda r: abs(lo + (r[0] + r[1]) / 2 - (at[i - 1] if at else width * i / n_columns)))
            cuts.append(left + lo + (s + e) // 2)
        edges = [left] + cuts + [right]
        return list(zip(edges[:-1], edges[1:]))
    blank = floor < np.median(smooth) * 0.5
    gutters = [(s, e) for s, e in runs(blank) if s > width * 0.12 and e < width * 0.88]
    cuts = [left + int(s + np.argmin(smooth[s:e])) for s, e in gutters]
    edges = [left] + cuts + [right]
    return [(a, b) for a, b in zip(edges[:-1], edges[1:]) if b - a > width * 0.12]


def _standing(block, reach: float):
    """Which pixel columns of `block` hold a vertical run of ink longer than
    `reach` — a scan's edge, a rule: no letter's stroke is that long."""
    padded = np.vstack([np.zeros((1, block.shape[1]), bool), block, np.zeros((1, block.shape[1]), bool)])
    out = np.zeros(block.shape[1], bool)
    d = np.diff(padded.astype(np.int8), axis=0)
    for x in np.where(block.any(axis=0))[0]:
        s, e = np.where(d[:, x] == 1)[0], np.where(d[:, x] == -1)[0]
        out[x] = (e - s).max() > reach
    return out


#: Lines rising a few pixels toward the page's edge leave ink in every row
#: between them, 4-12% of the width, where a level column's tight lines leave
#: under 2: a row between lines is then one with less than this share of the
#: ink of the column's fuller rows (their 75th percentile).  Anthon leaves
#: 274, 1018, 1024: column 2 one strip of 4,200 px, past what the model
#: accepts, and never read (2026-12-22).
TIGHT = 0.4


def strips(dark, top, bottom, a, b, max_h=MAX_H, keep=()) -> list[tuple[int, int]]:
    """Rows [top, bottom) of one column cut into strips of at most `max_h`
    (None: the column whole, one strip), each cut in the middle of a white
    band — never through a line, and never inside a `keep` span (y0, y1): a
    figure and its caption, which a strip holds whole, however tall.  Ink
    standing down most of the column (a scan's dark edge, a rule at the
    column's side) is no line's, and would leave no white band anywhere:
    it is set aside before rows are measured.

    A white band beside a THIN run of ink is no place to cut: a fraction's
    bar, or an overline, belongs with what it divides or marks.  At full
    resolution the white between a display fraction's numerator and its bar
    is a band like any other, and a cut there (ALGEBRAIC FORMS, ws p670)
    gave one strip four bare numerators and the next their denominators."""
    if max_h is None:
        return [(top, bottom)] if bottom - top > 20 else []
    block = dark[top:bottom, a:b]
    line = _line_height(dark, top, bottom, a, b)
    if bottom - top > 0:
        block = block[:, ~_standing(block, 4 * line)]
    ink = block.sum(axis=1)
    per_row = ink > (b - a) * 0.003
    thin = max(3.0, line / 4)
    inked = runs(per_row)
    ends_at = {e: s for s, e in inked}         # an inked run, by the row it ends at
    starts_at = {s: e for s, e in inked}
    cuts = [top + (s + e) // 2 for s, e in runs(~per_row) if e - s >= 3
            and (s not in ends_at or s - ends_at[s] >= thin)
            and (e not in starts_at or starts_at[e] - e >= thin)]
    # Type set tight leaves no white row where descenders meet the next line's
    # ascenders.  Only where the white rows leave a stretch longer than a strip
    # may be, the least-inked row between two lines serves instead: it touches
    # a tail or two, never a line's body.
    # Then, where even that leaves one, lines told by the stretch's own ink
    # (`TIGHT`), and of those rows the clearer half.
    for last in (False, True):
        marks = [top] + sorted(c for c in cuts if top < c < bottom) + [bottom]
        for s, e in zip(marks, marks[1:]):
            if e - s <= max_h:
                continue
            rows = ink[s - top:e - top]
            floor = TIGHT * np.percentile(rows, 75) if last else (b - a) * 0.02
            lines = runs(rows > floor)
            least = [gs + int(np.argmin(rows[gs:ge])) for (_, gs), (ge, _) in zip(lines, lines[1:]) if ge > gs]
            if last and least:
                clear = np.median(rows[least])
                least = [y for y in least if rows[y] <= clear]
            cuts += [s + y for y in least]
    cuts.sort()
    candidates = [c for c in cuts if top < c < bottom
                  and not any(y0 - 3 <= c <= y1 + 3 for y0, y1 in keep)] + [bottom]
    out, start, last_ok = [], top, None
    for c in candidates:
        if c - start <= max_h:
            last_ok = c
            continue
        end = last_ok if last_ok is not None else c      # one line taller than max_h
        out.append((start, end))
        start, last_ok = end, (c if c - end <= max_h else None)
    if bottom - start > 20:
        out.append((start, bottom))
    return [(s, e) for s, e in out if e - s > 20]


#: The line pitch is sought between these, in pixels (a fleck's height below,
#: a heading set apart above).
PITCH_MIN, PITCH_MAX = 8, 300
#: A peak matching at least this share of the best is a candidate pitch.
PEAK_SHARE = 0.7


def _line_height(dark, top, bottom, a, b):
    """The pitch of the block's lines of type: the spacing at which its
    row-by-row ink best matches itself.  Lines repeat; a column rule, the
    scan's dark edge or toned paper add the same ink to every row, which the
    mean takes away; type set so close that no row between lines is white
    repeats all the same.  Measured as runs of inked rows instead, Anthon's
    leaf 401 gave one 2,080-pixel "line" (a rule in every row) and leaf 1450
    6.5 (flecks)."""
    profile = dark[top:bottom, a:b].sum(axis=1).astype(float)
    n = len(profile)
    hi = min(PITCH_MAX, n // 3)
    if hi <= PITCH_MIN or not profile.any():
        return 30.0
    profile -= profile.mean()
    ac = np.correlate(profile, profile, mode="full")[n - 1:]
    if ac[0] <= 0:
        return 30.0
    # Every multiple of the pitch matches too, and a page broken by displays
    # or set in list rows can match best at two lines or five: the pitch is
    # the FIRST peak that matches nearly as well as the best.
    window = ac[PITCH_MIN:hi]
    best = window.max()
    peaks = [i for i in range(1, len(window) - 1)
             if window[i] >= window[i - 1] and window[i] >= window[i + 1] and window[i] >= PEAK_SHARE * best]
    return float(PITCH_MIN + (peaks[0] if peaks else int(np.argmax(window))))


# ── type size: a print fact the pixels measure, the eye misses ───────────────
#: A window this tall slides down a column, a quarter of it at a step: its
#: line pitch is measured by `_line_height` (autocorrelation — the touching
#: lines of small type do not matter, as they do to a white-row count).
PITCH_WINDOW = 160
#: Smaller type: a pitch between these shares of the body type's.  EB1911,
#: 2026-10-11: body 40-41 px, small 32-33 (0.80); below, a table's rules or a
#: figure's hatching, which have no line pitch.
SMALL_TYPE_SHARE = (0.65, 0.9)


def _pitches(dark, box) -> list[tuple[int, float]]:
    x0, y0, x1, y1 = box
    step = PITCH_WINDOW // 4
    return [(y, _line_height(dark, y, y + PITCH_WINDOW, x0, x1))
            for y in range(y0, max(y0 + 1, y1 - PITCH_WINDOW), step)]


#: The body type is the largest pitch at least this share of a page's windows
#: share (within 2 px): a heading or a display is too rare to pass for it, and
#: a page mostly in small type still shows its body type in a few paragraphs.
BODY_SHARE = 0.05


def small_type(level: Image.Image, boxes) -> list[list[tuple[int, int]]]:
    """For each column box, (y0, y1) of each run of SMALLER type in it (page
    pixels).  The body type is the PAGE's (`BODY_SHARE`) — a column mostly in
    small type (vol 18 p296's second) is measured against the page's body,
    not its own commonest pitch; a window whose pitch is a share of the body's
    in `SMALL_TYPE_SHARE` is small type.  Measured, not judged: the model,
    reading or judging, took a column's opening lines in body type for small
    (vol 18 p296) and missed small type running on at a column's head (vol 26
    p169, vol 24 p251)."""
    dark = levels(level) < INK
    per = [_pitches(dark, b) for b in boxes]
    usable = sorted(p for ps in per for _, p in ps if p >= 15)
    if not usable:
        return [[] for _ in boxes]
    need = BODY_SHARE * len(usable)
    body = max(p for p in usable if sum(1 for q in usable if abs(q - p) <= 2) >= need)
    lo, hi = SMALL_TYPE_SHARE
    step = PITCH_WINDOW // 4
    out = []
    for ps in per:
        runs: list[tuple[int, int]] = []
        for y, p in ps:
            if not lo * body <= p <= hi * body:
                continue
            a, b = y + step, y + PITCH_WINDOW - step    # the window's middle: where it is sure
            if runs and a <= runs[-1][1] + step:
                runs[-1] = (runs[-1][0], b)
            else:
                runs.append((a, b))
        box = boxes[len(out)]
        refined = [(_edge(dark, box, a, body, rising=True), _edge(dark, box, b, body, rising=False))
                   for a, b in runs if b - a >= 2 * step]
        # edges that cross: the fine look found no small type where the coarse
        # one did — no run (vol 18 p430: a drawing's "pitch", 1677..1643)
        out.append([(a, b) for a, b in refined if b > a])
    return out


#: An edge between sizes, found to within a few pixels: a window about two
#: lines tall slides across the coarse edge (± REACH), `FINE_STEP` at a time.
FINE_WINDOW, FINE_STEP, REACH = 80, 6, 120


def _edge(dark, box, y, body, rising: bool) -> int:
    """Where the small type really begins (`rising`) or ends near `y`: the
    first centre, scanning down, at which a narrow window's pitch turns small
    (or back to body).  The coarse window places an edge only to a line or
    two (vol 18 p296: "Rain and Snow Gauge", in body type, fell a line inside
    the small run); a bar a line too long invites the very mismarking it is
    there to prevent."""
    x0, y0, x1, y1 = box
    lo, hi = SMALL_TYPE_SHARE
    half = FINE_WINDOW // 2
    for c in range(max(y0 + half, y - REACH), min(y1 - half, y + REACH), FINE_STEP):
        p = _line_height(dark, c - half, c + half, x0, x1)
        small = lo * body <= p <= hi * body
        if small == rising and p >= 15:
            return c
    return y




def type_pitches(level: Image.Image, boxes) -> tuple[float, float] | None:
    """(body pitch, small pitch) of a page by `small_type`'s rule — the body
    the page's (`BODY_SHARE`), the small the median of the windows in
    `SMALL_TYPE_SHARE` of it (the body's share, when none are) — or None for a
    page with no measurable type."""
    dark = levels(level) < INK
    usable = sorted(p for b in boxes for _, p in _pitches(dark, b) if p >= 15)
    if not usable:
        return None
    need = BODY_SHARE * len(usable)
    body = max(p for p in usable if sum(1 for q in usable if abs(q - p) <= 2) >= need)
    lo, hi = SMALL_TYPE_SHARE
    small = [p for p in usable if lo * body <= p <= hi * body]
    return body, (float(np.median(small)) if small else (lo + hi) / 2 * body)


#: A paragraph is measured over its first lines only: a paragraph's opening is
#: text, and a display further on disturbs the pitch.  The shortest window
#: that settles it is taken — about three lines first (vol 11 p317: a
#: fraction in "Finally …"'s fifth line spoilt a 200-px window, and the
#: paragraph inherited the wrong size), longer only where that cannot.
PARAGRAPH_PROBES = (3.2, 4.5, 6.0)          # in lines of the page's body type
PARAGRAPH_PROBE = 200                       # the longest, in pixels, for a tick shared
#: A measured pitch within this many pixels of the body's or the small's is
#: that size; between, the paragraph is not measured.
PITCH_TOLERANCE = 3


def paragraph_type(level: Image.Image, box, starts: list[int], pitches) -> list[str | None]:
    """Each paragraph's type, "body" or "small", MEASURED: its line pitch over
    its own first lines, from `starts` (page y, where the reading records each
    paragraph begins) — never a column's, never the eye's.  A paragraph too
    short to measure before the next begins (two may share a tick) is measured
    a `PARAGRAPH_PROBE` on from its start; still unmeasured, None — the caller
    decides by the book's rules (a paragraph continued across a column keeps
    its size; a display takes the size of the text before it).  Checked
    against the print on five paragraphs (EB1911, 2026-10-11): all five right,
    where the model reading and the model judging each erred."""
    if pitches is None:
        return [None] * len(starts)
    body, small = pitches
    x0, y0, x1, y1 = box
    dark = levels(level) < INK
    out: list[str | None] = []
    def size_of(pitch):
        return "body" if abs(pitch - body) <= PITCH_TOLERANCE else \
            "small" if abs(pitch - small) <= PITCH_TOLERANCE else None

    for k, y in enumerate(starts):
        nxt = starts[k + 1] if k + 1 < len(starts) else y1
        a = max(y, y0)
        room = nxt - a if nxt - a >= 2.5 * small else PARAGRAPH_PROBE   # a tick shared: look on
        found = None
        for lines in PARAGRAPH_PROBES:
            b = min(a + int(lines * body), a + room, y1)
            # three full lines at least: fewer give no true pitch (vol 24 p601's
            # two-line "The commercial element …" at a column's foot measured
            # small; it is body)
            if b - a < PARAGRAPH_PROBES[0] * body:
                continue
            found = size_of(_line_height(dark, a, b, x0, x1))
            if found:
                break
        out.append(found)
    return out


#: The margin added to the left of the image the model reads: white, never on
#: the column itself, so nothing drawn there can touch the print.  In it, a
#: tick every TICK_EVERY page pixels labelled with its page y (the reading
#: records where each paragraph begins by these), and a mid-grey bar beside
#: measured small type (never ink: INK is darker).
MARGIN_PX, TICK_EVERY = 72, 100
TYPE_BAR_PX, TYPE_BAR_GREY = 8, 170


def margin_marks(crop: Image.Image, box, runs) -> Image.Image:
    """The image the model reads: the column, and to its left a white margin
    holding page-y ticks (`TICK_EVERY`) and a grey bar beside each run of
    small type (`small_type`) — measured facts shown where they are, so the
    reading can record them and the judge check them."""
    from PIL import ImageDraw
    img = Image.new("RGB", (crop.width + MARGIN_PX, crop.height), "white")
    img.paste(crop.convert("RGB"), (MARGIN_PX, 0))
    d = ImageDraw.Draw(img)
    top = box[1]
    for y in range((top // TICK_EVERY + 1) * TICK_EVERY, box[3], TICK_EVERY):
        r = y - top
        d.line((MARGIN_PX - 26, r, MARGIN_PX - 14, r), fill=(60, 60, 60), width=2)
        d.text((2, max(0, r - 6)), str(y), fill=(60, 60, 60))
    for a, b in runs:
        d.rectangle((MARGIN_PX - TYPE_BAR_PX - 2, max(0, a - top), MARGIN_PX - 2, min(img.height, b - top)),
                    fill=(TYPE_BAR_GREY,) * 3)
    return img


# ── the ink's own opinion of where the figures are (a cross-check only) ─────
INK_FIGURE_LINES = 3      # taller than this many text lines …
INK_FIGURE_DENSITY = 0.20  # … and denser than any text (text measures ≤ ~0.16)


def ink_figures(dark, top, bottom, a, b) -> list[tuple[int, int]]:
    """(y0, y1) of each band the ink alone takes for a figure: an inked run with
    no white row in it, taller than a few lines and denser than type."""
    region = dark[top:bottom, a:b]
    rr = runs(region.sum(axis=1) > (b - a) * 0.003)
    line = float(np.median([e - s for s, e in rr])) if rr else 0.0
    return [(top + s, top + e) for s, e in rr
            if e - s > INK_FIGURE_LINES * line and region[s:e].mean() > INK_FIGURE_DENSITY]


# ── type beside a figure: the print set it inset ────────────────────────────
#: The share of ink, across the middle three fifths of a figure's height, in
#: its column beside it, above which type runs there.  Measured on the EB1911
#: desk's 53 figures (2026-10-15): type beside, 0.138-0.313; nothing beside,
#: 0.023 at most.
BESIDE_TYPE = 0.05
BESIDE_GAP = 20       # pixels left clear of the figure's own edge
#: Type beside a figure is never narrower than this share of its column — on
#: the desk's figures, 0.35 at least.  A narrower gap holds no type, only the
#: drawing running past its box: Fig. 114's stem (vol 24 p. 978, 0.14), Fig.
#: 4's axis (vol 28 p. 429, 0.08), each read as type when it was not.
BESIDE_MIN = 0.25


def inset_side(dark, column, box) -> str | None:
    """The side of its column a figure stands on when the print sets type
    beside it — "left": the type runs down its right — or None: nothing is
    printed beside it, and it stands across its column's lines alone.
    `column` and `box` are (x0, y0, x1, y1) on the same page as `dark`."""
    x0, y0, x1, y1 = box
    h = y1 - y0
    top, bottom = y0 + h // 5, y1 - h // 5
    if bottom <= top:
        return None

    least = BESIDE_MIN * (column[2] - column[0])

    def typed(a, b):
        return b - a >= least and dark[top:bottom, a:b].mean() > BESIDE_TYPE

    left = typed(column[0] + 10, x0 - BESIDE_GAP)
    right = typed(x1 + BESIDE_GAP, column[2] - 10)
    if left == right:
        return None           # alone, or between type (never set so here)
    return "left" if right else "right"


# ── figures: read where they stand, cropped after ───────────────────────────
#: A figure's display crop reaches this many pixels past its located box.
FIGURE_PAD = 12


def _figure_span(fig) -> tuple[int, int]:
    """Rows a figure holds, its caption with it: no cut falls inside them."""
    cap = fig.get("caption") or fig["box"]
    return fig["box"][1], max(fig["box"][3], cap[3])


def _column_items(dark, top, bottom, a, b, figs, max_h):
    """("text" | "figure", box) for one column, in reading order.

    The column is read with its figures IN it: strips are cut only between
    lines and never through a figure or its caption (`strips`' `keep`), so a
    figure, its caption and the text beside it reach the model together, and
    the model marks where the figure stands (`transcribe.FIGURE_MARK`).  Each
    figure follows the strip that holds it, as the crop the page shows for
    that mark — never a hole cut in what is read.  Cutting figures OUT before
    reading lost text in every way a box can be wrong (EB1911, 2026-10): a
    box grown over type (SOUND, vol 25 p460), two figures merged over the
    paragraph between them (TIRE, vol 26 p1049), type below a caption left in
    no strip (SHIPBUILDING, vol 24 p1052), letters sliced at a box's edge."""
    keep = [_figure_span(f) for f in figs]
    cut_rows = strips(dark, top, bottom, a, b, max_h, keep=keep)
    items = []
    for n, (s, e) in enumerate(cut_rows):
        items.append(("text", (a, s, b, e)))
        last = n == len(cut_rows) - 1
        for f in reading_order(figs, key=lambda f: f["box"]):
            cy = (f["box"][1] + f["box"][3]) / 2
            if s <= cy < e or (last and cy >= e) or (n == 0 and cy < s):
                x0, y0, x1, y1 = f["box"]
                items.append(("figure", (max(a, x0 - FIGURE_PAD), max(top, y0 - FIGURE_PAD),
                                         min(b, x1 + FIGURE_PAD), min(bottom, y1 + FIGURE_PAD))))
    return items


def reading_order(figures: list, key=lambda f: f.box) -> list:
    """Figures in the order the page is read: top to bottom, and figures
    side by side — their heights mostly shared — left to right.  By top edge
    alone the right-hand of two figures set in a row came first when it
    stood a few pixels higher, and took the left one's caption (vol 21
    p. 508, figs 23-26)."""
    rows: list[list] = []
    for f in sorted(figures, key=lambda f: key(f)[1]):
        x0, y0, x1, y1 = key(f)
        if rows:
            r0 = min(key(g)[1] for g in rows[-1])
            r1 = max(key(g)[3] for g in rows[-1])
            if min(y1, r1) - max(y0, r0) >= SIDE_BY_SIDE * min(y1 - y0, r1 - r0):
                rows[-1].append(f)
                continue
        rows.append([f])
    return [f for row in rows for f in sorted(row, key=lambda f: key(f)[0])]


def _frame(grey):
    """(top, head split, bottom, left, right) of the page's text block, from
    the page's grey levels.  The sides are the type's as `type_mask` takes it:
    a column scanned pale at the page's edge is no margin (Century vol. 8, the
    spelling lists: the first of six lists lost; pp. 6580, 6604: the first
    letter of each line shaved, 2026-12-26)."""
    dark = grey < INK
    top, bottom = _body_rows(dark)
    block = type_mask(grey)[top:bottom] | dark[top:bottom]
    cols_any = np.where(block.sum(axis=0) > (bottom - top) * 0.002)[0]
    return (top, _head_split(dark, top, bottom, black_mask(grey)), bottom,
            int(cols_any.min()), int(cols_any.max()) + 1)


#: A printed column rule is narrower than this in any one row; type crossing a
#: column cut is wider somewhere (a serif, a bar, a bowl).
RULE_WIDTH = 7
RULE_REACH = 12


#: Paper left outside the type at the page's two sides (`plan`).
SIDE_PAD = 10


def _white_row(dark, y, step, left, right, reach, top, bottom):
    """The first row from `y` (moving by `step`) with no line's ink across the
    text block, within `reach` rows; else `y`."""
    for r in range(y, y + step * reach, step):
        if top <= r < bottom and dark[r, left:right].sum() <= (right - left) * 0.003:
            return r
    return y


#: An item's kind, as its name spells it: c1s3, c2f1.
ITEM_LETTER = {"text": "s", "figure": "f"}

#: Two located figures overlapping by more than this share of the smaller are
#: one figure.
SAME_FIGURE = 0.5


def _distinct(figures):
    """The located figures, one per drawing: boxes that mostly overlap are
    merged into their union (a caption kept from either).  Four small rings in
    a row, located one by one, each came back from its close look as the whole
    row (EB1911 vol 22 p706): four copies of one figure, and the later copies
    cut the column into nonsense."""
    out = []
    for f in sorted(figures, key=lambda f: (f["box"][1], f["box"][0])):
        x0, y0, x1, y1 = f["box"]
        for g in out:
            gx0, gy0, gx1, gy1 = g["box"]
            ix = max(0, min(x1, gx1) - max(x0, gx0))
            iy = max(0, min(y1, gy1) - max(y0, gy0))
            smaller = min((x1 - x0) * (y1 - y0), (gx1 - gx0) * (gy1 - gy0))
            if smaller > 0 and ix * iy > SAME_FIGURE * smaller:
                g["box"] = [min(x0, gx0), min(y0, gy0), max(x1, gx1), max(y1, gy1)]
                g["caption"] = g.get("caption") or f.get("caption")
                g["inset"] = bool(g.get("inset")) or bool(f.get("inset"))   # text beside, if either saw it
                break
        else:
            out.append(dict(f))
    return out


#: A figure spans the columns only if it reaches this share of a column's
#: width into the columns on BOTH sides of a gutter.
SPAN_REACH = 0.25


def spans_columns(box, cols) -> bool:
    """Does a located figure span the columns (a band of its own, the columns
    above and below it), rather than sit in one?  Its box must reach well into
    both sides of a gutter: a column's figure whose box the model drew a few
    dozen pixels past the gutter (EB1911 vol 24 p1051) is that column's — read
    as spanning, it took the other column's text into its image and the page
    below it was read across both columns at once."""
    x0, _, x1, _ = box
    for (a0, a1), (b0, b1) in zip(cols, cols[1:]):
        g = b0
        if g - x0 >= SPAN_REACH * (a1 - a0) and x1 - g >= SPAN_REACH * (b1 - b0):
            return True
    return False


def _crossing_a_gutter(across, cols):
    """The model's boxes of type set across the columns that do cross one.  A
    box inside a single column is that column's, whatever the model called it:
    Anthon's page number at the foot of column 2 (ws leaf 1457), taken for type
    across, put the columns' foot at its top edge — a cut through column 1's
    last line, read twice.  The columns here are the whole body's, cut before
    the across type is set aside; one column has no gutter to cross."""
    gutters = [a for a, _ in cols[1:]]
    if not gutters:
        return list(across)
    return [b for b in across if any(b[0] < g < b[2] for g in gutters)]


def _blocks_across(dark, split, bottom, left, right, across, spanning, reach):
    """The blocks set across the columns, top to bottom, as (top, bottom,
    figure | None): the type the model saw across them (`figures.locate_answer`)
    and the figures whose boxes cross a gutter — each edge snapped to the white
    beside it, overlapping blocks merged.  A block in the running head is the
    head's.  The ink measures nothing here: telling a title from a row that runs
    up to the column rule is the model's judgement."""
    blocks = []
    for x0, y0, x1, y1 in across:
        if (y0 + y1) / 2 >= split:
            blocks.append((y0, y1, None))
    for f in spanning:
        y0, y1 = f["box"][1], max(f["box"][3], (f.get("caption") or f["box"])[3])
        blocks.append((y0, y1, f))
    out = []
    for y0, y1, f in sorted(blocks, key=lambda b: b[0]):
        top = _white_row(dark, y0 + 3, -1, left, right, reach, split, bottom)
        end = _white_row(dark, y1 - 3, 1, left, right, reach, split, bottom)
        # No white row between the block and the body's edge (a footnote on
        # the last line): the block runs to that edge.
        if top == y0 + 3 and y0 - split <= reach:
            top = split
        if end == y1 - 3 and bottom - y1 <= reach:
            end = bottom
        # Overlapping, or too near to leave room for columns between them (a
        # line or two: the heading of Anthon's family tree, between its title
        # and its drawing): one block, read across.
        if out and top < out[-1][1] + 3 * reach // 2:
            t, e, g = out[-1]
            out[-1] = (t, max(e, end), g or f)
        else:
            out.append((max(top, split), min(end, bottom), f))
    return out


def _crossing_edges(dark, begin, end, left, right, cuts) -> int:
    """The ink's second opinion on the type across the columns: of the
    columns' first and last lines, how many cross a column cut (a printed
    rule along it is not type).  A title the model missed would — unless a word
    space falls on the cut; so may a row that runs up to the rule.  Weak, and
    meant to be: a disagreement is for a person to look at, never an answer."""
    lines = [(s, e) for s, e in runs(dark[begin:end, left:right].sum(axis=1) > (right - left) * 0.02)
             if e - s >= 6]
    n = 0
    for s, e in {lines[0], lines[-1]} if lines else ():
        for x in cuts:
            window = dark[begin + s:begin + e, x - RULE_REACH:x + RULE_REACH + 1]
            if any(e2 - s2 >= RULE_WIDTH and s2 <= RULE_REACH + 3 and e2 > RULE_REACH - 3
                   for row in window for s2, e2 in runs(row)):
                n += 1
                break
    return n


def _crossing(across, spanning, gutter) -> list[str]:
    """Why a page is not set purely in columns — every sign, none ranked: type
    the model located across them, a figure spanning them, or what the model
    saw crossing a gutter when asked (`figures.gutter`).  Empty for a page of
    columns.  The ink cannot answer this: measured on 16 EB1911 pages checked
    by eye (2026-10-11), a stroke-through-the-gutter test missed drawings in
    thin or broken lines (vol 24 p1000, p1038, vol 26 p1047), and ink near the
    gutter rated a plain page (TIRE, vol 26 p1049) above one a drawing crosses
    — a speck, a drawing's edge beside the gutter and a stroke across it are
    the same pixels to a threshold.  The model's look named all 16 right."""
    why = []
    if across:
        why.append(f"type across the columns ({len(across)})")
    if spanning:
        why.append(f"a figure across the columns ({len(spanning)})")
    for g in gutter:
        why.append(f"across the gutter: {g.get('kind', '?')} ({g.get('where', '?')}): {g.get('detail', '')}")
    return why




#: `type_mask`: the band (px) whose darkest type sets the ink across it — wider
#: than a gutter, so a gutter takes its threshold from the type either side
TYPE_REACH = 150
#: … and the least a pixel must fall below its paper to count as ink, so the
#: grain of a gutter's paper never does
PAPER_MARGIN = 25
#: Type whose darkest is darker than this is printed as type should be: its
#: threshold stays `INK`.  Raised everywhere, the threshold took a page's
#: show-through in its gutters for ink (vol. 1 pp. 307, 610; vol. 8 p. 6512:
#: cuts moved into a column, 2026-12-02); only FAINT type is measured
#: against itself.
FAINT_TYPE = 130
#: Faint type's threshold: this far from its darkest toward its paper
FAINT_SHARE = 0.4


#: `_type_near` measures in bands of this many pixels across.
TYPE_BAND = 16


def _type_near(grey, rows=slice(None)) -> tuple[np.ndarray, np.ndarray]:
    """Band by band across the page (`TYPE_BAND` px each): the darkest type
    within `TYPE_REACH`, and the band's paper — measured on `rows`."""
    rows = grey[rows][::2]
    bands = [rows[:, x:x + TYPE_BAND] for x in range(0, grey.shape[1], TYPE_BAND)]
    darkest = np.array([np.percentile(b, 1) for b in bands])
    paper = np.array([np.percentile(b, 90) for b in bands])
    reach = TYPE_REACH // TYPE_BAND
    near = np.array([darkest[max(0, i - reach):i + reach + 1].min() for i in range(len(bands))])
    return near, paper


def _across(thr, width) -> np.ndarray:
    """A threshold per band, as one per pixel column, ready to compare a page to."""
    return np.repeat(thr, TYPE_BAND)[:width][None, :]


def type_mask(grey, rows=slice(None)) -> np.ndarray:
    """The type, wherever it is printed or scanned faint: where the darkest
    type near a point across the page is lighter than `FAINT_TYPE`, a pixel is
    ink when darker than `FAINT_SHARE` of the way from that type to its paper;
    elsewhere, as everywhere before, `grey < INK`.  One threshold for a page
    took a column whose type fades from grey 64 to 155 across it for paper,
    and its faint half for a gutter (Century vol. 8 p. 6620: column 1 cut in
    two, 59 pages so, 2026-12-02).  For finding the gutters; everything else
    measures `grey < INK`.  `rows`: the rows whose type is measured."""
    near, paper = _type_near(grey, rows)
    faint = near + FAINT_SHARE * (paper - near)
    thr = np.where(near > FAINT_TYPE, np.maximum(INK, np.minimum(faint, paper - PAPER_MARGIN)), INK)
    return grey < _across(thr, grey.shape[1])


#: `black_mask`: type's black is at most this much lighter than the darkest
#: type near it
BLACK_LIFT = 30


#: The rows under the top of the text block whose type sets the black of its
#: running head: a scan fades toward its top, and the type a page's height
#: away is no measure of its head (vol. 8 p. 6514: the page number, grey
#: ~120, taken for paper against the darker type below)
HEAD_REACH = 600


def black_mask(grey, rows=slice(None)) -> np.ndarray:
    """Black ink, as the type near it is printed: darker than `BLACK`, or than
    the darkest type within `TYPE_REACH` lifted by `BLACK_LIFT`, whichever is
    lighter — never as light as `INK`.  Below type printed black, a tint or
    show-through (grey 111-140) has none, as before; faint type keeps its own.
    One `BLACK` for every page took a running head printed faint (its darkest
    grey 78-94) for paper, and the head for the first body line below it,
    which was never read (Century vol. 8 p. 6298: five lines in each column,
    2026-12-03).  `rows`: the rows whose type is measured."""
    near, _ = _type_near(grey, rows)
    thr = np.clip(near + BLACK_LIFT, BLACK, INK - 1)
    return grey < _across(thr, grey.shape[1])


#: `plan`: the gutters are measured on the rows no figure holds, if those are
#: at least this share of them; where figures stand in nearly every row, two
#: lines of type clear of them show no gutter (Century vol. 8 p. 6751)
CLEAR_ROWS = 0.1


def page_columns(level: Image.Image, n_columns: int | None = None,
                 column_width: int | None = None) -> list[tuple[int, int]]:
    """The column extents of a deskewed page — as many as the book says it
    prints (`n_columns`), else as the ink shows (`columns`), the ink taken as
    `type_mask` takes it."""
    grey = levels(level)
    _, split, bottom, left, right = _frame(grey)
    return columns(type_mask(grey), split, bottom, left, right, n_columns, column_width)


def plan(img: Image.Image, figures: list[dict], max_h: int | None = MAX_H,
         angle: float | None = None, n_columns: int | None = None,
         across: list | tuple = (), gutter: list | tuple = (),
         cuts: tuple[int, ...] = (), column_width: int | None = None) -> Plan:
    """The page cut into reading-order items.  `figures` are the located figures
    (`wikikit.scan.figures`), in page pixels of the DESKEWED page: each
    {"box", "caption" | None, "inset"}; an empty list is a page with none.
    `max_h`: the tallest strip, or None to read each column whole.

    `across`: the boxes of type set across the columns, as the same look
    located them (`figures.locate_answer`) — read across, as column 0.
    `gutter`: what the model saw crossing a gutter (`figures.gutter`), for
    `Plan.crossing`; it moves no cut.
    `n_columns`: how many columns the book says this page prints (`columns`) —
    for a page whose ink misleads the gutter finder; None, as the ink shows.
    `column_width`: how wide it says a column is (`columns`).
    `cuts`: where the book says the page divides (`layout.PageLayout.cuts`):
    nothing is measured but the page's sides, and no figure is cropped.

    The page is cut into BANDS down its height: each block set across the
    columns — type the model saw across them, or a figure whose box crosses a
    gutter — is a band of its own, read across as column 0; between them, each
    band is cut into its own columns, read column by column.  A title at the
    top and a footnote at the foot are such blocks; so is a family tree in the
    middle of a page (Anthon leaf 1450), with columns above it and below."""
    if angle is None:
        angle = skew_angle(img)
    grey = levels(deskew(img.convert("L"), angle))
    dark = grey < INK
    top, split, bottom, left, right = _frame(grey)
    out = Plan(angle, [])
    if cuts:
        edges = [*cuts, grey.shape[0]]
        out.items = [Item("head", (left, 0, right, cuts[0]), 0, "head")] + [
            Item("text", (left, a, right, b), 1, f"c1s{n}") for n, (a, b) in enumerate(zip(edges, edges[1:]), 1)]
        return out
    figures = _distinct(figures)
    # The gutters are where the TYPE parts: measured on the rows no figure
    # holds.  A drawing near or across the gutter fills it, and measured
    # through the drawing the gutter moved into a column (EB1911 vol 24
    # p1052, 127 px: column 2's first letters cut off down the page).
    # The type as `type_mask` takes it, faint or not.
    page_type = type_mask(grey)
    # Nor is the type measured there: an engraving's black beside a faint
    # column passed for its type's, and the column for paper (Century vol. 8
    # pp. 6788, 6796).
    clear = np.ones(len(grey), bool)
    for f in figures:
        y0, y1 = _figure_span(f)
        clear[max(0, y0 - FIGURE_PAD):y1 + FIGURE_PAD] = False
    type_ink = type_mask(grey, clear) if figures and clear.any() else page_type.copy()
    type_ink[~clear] = False

    def columns_of(y0, y1):
        ink = type_ink if clear[y0:y1].mean() >= CLEAR_ROWS and type_ink[y0:y1, left:right].any() else page_type
        return columns(ink, y0, y1, left, right, n_columns, column_width)

    whole = columns_of(split, bottom)
    # The running head ends over each column where the column's own piece of
    # it does: the body begins at the highest of those, the head at the lowest
    # (it is read as a running head only, so what it overlaps is read once).
    black = black_mask(grey, rows=slice(top, top + HEAD_REACH))
    heads = _column_heads(page_type, black, top, bottom, split, whole)
    split = min(heads)
    out.items.append(Item("head", (left, top, right, max(heads)), 0, "head"))
    line = _line_height(dark, split, bottom, left, right)
    gutters = [a for a, _ in whole[1:]]
    across = _crossing_a_gutter(across, whole)
    spanning = [f for f in figures if spans_columns(f["box"], whole)]
    in_column = [f for f in figures if f not in spanning]
    blocks = _blocks_across(dark, split, bottom, left, right, across, spanning, int(2 * line))

    def head_over(a, b, y0):
        """Where a column of the first band begins: under its own piece of
        the running head (the whole page's column its middle falls in)."""
        if y0 != split:
            return y0
        mid = (a + b) / 2
        return max(y0, next((h for (wa, wb), h in zip(whole, heads) if wa <= mid < wb), y0))
    counts: dict[tuple[int, str], int] = {}
    model_ink: dict[int, list[int]] = {}

    def add(kind, box, ci):
        key = (ci, kind)
        counts[key] = counts.get(key, 0) + 1
        out.items.append(Item(kind, tuple(int(v) for v in box), ci,
                              f"c{ci}{ITEM_LETTER[kind]}{counts[key]}"))

    def columned(y0, y1):
        if y1 - y0 < line or not (dark[y0:y1, left:right].sum(axis=1) > (right - left) * 0.003).any():
            return
        cols = columns_of(y0, y1)
        model_ink.setdefault(0, [0, 0])[1] += _crossing_edges(dark, y0, y1, left, right, [a for a, _ in cols[1:]])
        for ci, (a, b) in enumerate(cols, 1):
            mine = [f for f in in_column if a <= (f["box"][0] + f["box"][2]) / 2 < b
                    and y0 <= (f["box"][1] + f["box"][3]) / 2 < y1]
            mi = model_ink.setdefault(ci, [0, 0])
            mi[0] += len(mine)
            mi[1] += len(ink_figures(dark, y0, y1, a, b))
            # the lines as `type_mask` takes them: by `INK` a pale column shows
            # none, and its strips were cut through words (vol. 8 leaves 852-858)
            for kind, box in _column_items(page_type, head_over(a, b, y0), y1, a, b, mine, max_h):
                add(kind, box, ci)

    y = split
    for b0, b1, fig in blocks:
        columned(y, b0)
        for kind, box in _column_items(dark, b0, b1, left, right, [fig] if fig else [], max_h):
            add(kind, box, 0)
        y = max(y, b1)
    columned(y, bottom)
    model_ink.setdefault(0, [0, 0])[0] = len(across)
    for ci, (model, ink) in model_ink.items():
        if (ci == 0 and ink) or (ci > 0 and model != ink):
            out.disagreements[ci] = (model, ink)
    out.crossing = _crossing(across, spanning, gutter)
    # An item with no area is not an item: a page with no gap under its first
    # line (a title page) has no separate running head, and a band can close
    # where it opened.  Nothing on the page lies in it.
    out.items = [it for it in out.items if it.box[2] > it.box[0] and it.box[3] > it.box[1]]
    out.items = _along_the_rule(dark, out.items, left, right)
    # paper left outside the type at the page's sides: faint letters fade
    # past the ink that places the side
    outer = {left: max(0, left - SIDE_PAD), right: min(grey.shape[1], right + SIDE_PAD)}
    out.items = [it if it.kind == "figure" else replace(it, box=(
        outer.get(it.box[0], it.box[0]), it.box[1], outer.get(it.box[2], it.box[2]), it.box[3]))
        for it in out.items]
    return out
