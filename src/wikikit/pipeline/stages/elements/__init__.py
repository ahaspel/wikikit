"""Extract, process, and reassemble embedded elements in wikitext.

Embedded elements (tables, images, footnotes, poems, math, scores)
are extracted from the raw wikitext into a registry, the remaining
text is transformed (bold, italic, links, etc.), then each element
is processed recursively and reassembled into the final text.

The key rule: extract outermost first, process innermost first.
Each element processor calls the same extract-process-reassemble
on its own content, so nesting (e.g. footnotes inside tables)
is handled naturally by recursion.
"""
from __future__ import annotations

import re
from dataclasses import replace as _dc_replace
from typing import Callable

from wikikit.pipeline.stages.elements._context import ElementContext
from wikikit.pipeline.stages.elements._ref import (
    _process_ref,
    _process_ref_self,
    _ref_attrs,
)
from wikikit.pipeline.stages.elements._image import (
    _process_genealogy,
)
from wikikit.pipeline.stages.elements._dual_line import _process_dual_line
from wikikit.pipeline.stages.elements._link import (
    _LINK_LABELS, _link_display,
    _wrap_article_link, _wrap_target_first, _wrap_cross_work, _wrap_selfref,
    _wrap_author_link, _wrap_fragment_link, _wrap_wikilink, ln_marker)
from wikikit.pipeline.stages.elements._contributor import (
    _process_contributor_footer)
from wikikit.pipeline.stages.elements._spacer import process_spacer
from wikikit.pipeline.stages.elements._frame import (
    process_refs, process_missing)
from wikikit.pipeline.stages.elements._hanging import process_hanging_indent
from wikikit.pipeline.stages.elements._brace import process_brace
from wikikit.pipeline.stages.elements._toc import process_toc_row
from wikikit.pipeline.stages.elements._content import (
    _content_parse, _wrap_content_extract)
from wikikit.pipeline.stages.elements._math import (
    _process_math_equation,
)
from wikikit.pipeline.stages.elements._leaf import (
    _process_math,
    _process_ppoem,
    _process_score,
)
from wikikit.pipeline.stages.elements._registry import (
    ElementRegistry,
    IMAGE_LABELS,
    PLACEHOLDER_RE,
    TABLE_LABELS,
    substitute_children,
)
from wikikit.markers import strip_marker_tokens
from wikikit.pipeline.stages.elements._indent import (
    process_indent, process_indent_block)
from wikikit.pipeline.stages.elements._list import (
    extract_hash_lists, process_list, process_list_item)
from wikikit.pipeline.stages.elements._section import (
    _process_section,
)
from wikikit.pipeline.stages.elements._anchor import (
    _anchor_display, _wrap_anchor)
from wikikit.pipeline.stages.elements._tables import (
    _process_inline_glyph_wrapper,
    _process_table_unified,
)
from wikikit.pipeline.stages.elements._table_decompose import _tag


# Range-style header: `N–M.—TITLE.<br />` (GEM plate captions, similar
# numbered-section openers).  Acts as a top-level label (depth 0) for
# the indented numbered items that follow.  Required to be SHORT and
# end with `<br />` so prose paragraphs that happen to start with
# `1–5.` don't false-match.

def _is_compound_table(raw: str,
                       inner_registry: ElementRegistry | None) -> bool:
    """Detect data tables with nested sub-tables in cells.

    Two signals, both required:

      * Header carries a data-table indicator (`border=N`, `rules=`,
        or `class="…wikitable|tablecolhd|border…"`) on the `{|…`
        opener line.  Inspected from raw bytes — the walker doesn't
        classify table-opener attributes.

      * The table has nested wikitables as direct children.  Under
        bottom-up walking, any nested `{|…|}` blocks have already
        been extracted as TABLE-typed elements in
        ``inner_registry.elements`` — replacing an earlier raw-byte
        ``\\{\\|`` / ``\\|\\}`` depth scan.

    Returns True when both signals are present — the table is a real
    data table that needs parallel-sub-table-row processing in
    ``_process_compound_table``.
    """
    header = raw.split("\n", 1)[0]
    has_data = bool(
        re.search(r'border\s*=\s*"?[1-9]', header, re.IGNORECASE) or
        re.search(r'rules\s*=', header, re.IGNORECASE) or
        re.search(r'class\s*=\s*"[^"]*(?:wikitable|tablecolhd|border)',
                   header, re.IGNORECASE))
    if not has_data:
        return False
    if inner_registry is None:
        return False
    return any(t == "TABLE" for t, _ in inner_registry.elements.values())


# ── Processing ────────────────────────────────────────────────────────

# Producer handler signature.  All producers share this shape:
#   (raw, inner, context, inner_registry) -> marker
# `raw` is the source bytes of the element (with delimiters); `inner`
# is the delimiter-stripped content with child placeholders.  Most
# producers use `inner` + the child registry; the leaf cases
# (CHART2, IMAGE, COMPOUND_TABLE) use `raw` and ignore the rest.
_ElementHandler = Callable[
    [str, str, ElementContext, "ElementRegistry | None"], str]


def _passthrough_inner(raw, inner, context,
                       inner_registry):
    return inner


def _cell_markers(inner_registry) -> list:
    """The produced markers of a decompose node's CELL children, IN ORDER, empties kept.

    Iterate `.elements` (every placeholder, source order) — NOT `.markers` (which omits an
    empty marker) — so a decompose producer reassembling its layout keeps every slot in
    position: a blank running-header margin, a missing TOC value, an empty fraction part."""
    if inner_registry is None:
        return []
    return [inner_registry.markers.get(ph, "") for ph in inner_registry.elements]


def _process_cell(tag, raw, inner, reg):
    """A TD / TH cell: substitute the child markers into the cell body, then
    `.strip(' \\t')`, and wrap in the tag with the raw attr-slot folded (`_tag`).

    The strip must run AFTER substitution — the whitespace it trims is often a
    DECODED `{{spaces|N}}` padding (`{{spaces|2}}Year{{spaces|2}}`), literal
    space only once the SPACER producer has run, not at classify time.  This
    reproduces the former `_tag(td, attr, recurse(content).strip(' \\t'))` exactly;
    `produce_tree`'s own child substitution afterwards is then a no-op (every
    placeholder is already resolved here).  Empty child markers substitute to ''
    (matching `produce_tree`), so a cell whose only content dropped strips to ''."""
    body = inner
    if reg is not None:
        body = substitute_children(body, reg)
    return _tag(tag, raw, body.strip(" \t"))


_HYPHEN_MAP = None


def _hyphen_map():
    """Lazy-load the book's dehyphenation map (built by tools/build_hyphen_map.py).

    A book that does not declare one gets `{}`: every wrap 'leaves', which is
    the honest default for text nobody has measured.  A book that DECLARES one
    and cannot read it raises — this used to swallow OSError and ValueError
    into `{}`, so a lost or corrupt map left every line-wrap hyphen in the
    text of every article, with nothing to say why."""
    global _HYPHEN_MAP
    if _HYPHEN_MAP is None:
        import json
        from wikikit.corpora import current_corpus
        book = current_corpus()
        _HYPHEN_MAP = (json.loads(book.data("hyphen_map.json").read_text(encoding="utf-8"))
                       if book.has_data("hyphen_map.json") else {})
    return _HYPHEN_MAP


# A word broken across a LINE/COLUMN WRAP reaches the body producer as
# `X-<sep>Y` where <sep> is real whitespace (a raw newline, a collapsed
# `<br>`).  Only there is the hyphen ambiguous — artifact of the wrap or a
# real compound — and only there does the corpus map vote: drop (the corpus
# prefers `XY` solid), keep (real compound), or — absent — leave the split
# alone (suspended hyphen / non-word).
# A CONTIGUOUS hyphen is not voted on AT ALL: it is what the transcription
# prints mid-line, and the print is its own authority — the edition sets
# `Süd-arabische Chrestomathie` on one page and `Südarabische` on another
# (user-verified against the scan), and the break-agnostic `\s*` was
# rewriting 10,540 printed hyphens (`table-land`, `small-pox`) to the
# corpus-majority spelling across 4,971 articles.
# `strings.LETTER`, not `[A-Za-z]`: the ASCII class fragmented accented words
# and applied ANOTHER pair's vote (`arrière-pensée` read as `re-pens` → drop).
from wikikit.util.strings import LETTER as _LETTER
from wikikit.wikitext import decode_pipe_entities
_HYPHEN_RE = re.compile(rf"({_LETTER}{{2,}})-\s+({_LETTER}{{2,}})")
# The contiguous form exists for ONE caller: a shoulder heading.  A shoulder
# is a print INSERT with a very narrow measure, so nearly every hyphen in one
# is the insert's own wrap — and the transcriber often joins the lines while
# keeping the hyphen, leaving it contiguous ("Differenti-ation").  The site
# gives shoulders the whole right margin, so there the vote applies with or
# without a separator (user ruling, 2026-08-16).
_HYPHEN_CONTIG_RE = re.compile(rf"({_LETTER}{{2,}})-\s*({_LETTER}{{2,}})")


def _dehyphenate(text, contiguous=False):
    mp = _hyphen_map()

    def _repl(m):
        x, y = m.group(1), m.group(2)
        v = mp.get(f"{x.lower()}-{y.lower()}")
        if v == "drop":
            # A wrap never breaks between two capitals; a hyphen that does is a
            # proper name or acronym (Ba-Hima, Ba-Rotse, CO-NH) — the hyphen IS
            # part of the name, not an artifact — so keep it.
            if x[:1].isupper() and y[:1].isupper():
                return m.group(0)
            return x + y
        if v == "keep":
            return x + "-" + y
        return m.group(0)                              # absent → leave

    return (_HYPHEN_CONTIG_RE if contiguous else _HYPHEN_RE).sub(_repl, text)


# ── A body run that RESUMES a sentence, rather than opening a paragraph ──────
#
# The book sets prose FLUSH when a display block interrupted a running sentence
# and INDENTS it when a new paragraph starts.  The transcription does not record
# which, and cannot be made to: Wikisource renders EB1911 with no `text-indent`
# at all, so a transcriber got no feedback that would make them encode the
# difference, and the blank line that might have carried it is noise (after
# `{{center|…}}`: blank line 26% continuations, single newline 41% — mixtures
# both).  So the fact has to be recovered, and there are exactly two witnesses:
#
#   * the BLOCK's own last character is `,` `;` or `:` — the sentence that ran
#     into it had not ended.  The text BEFORE the block will not do: a displayed
#     formula is part of the sentence and routinely ENDS it ("we must write
#     [HCl+KOH=KCl+H₂O]."), which is why that test over-counts sixfold.
#   * the RESUMPTION opens with a word that cannot begin a sentence.
#
# Both firing was read against the scans at 46 sites drawn at random, with no
# failures — every one flush in the book (AETHER vol 1 p.297 carries three in a
# single column).  Neither witness alone is trusted: "thus" can open a genuine
# new paragraph, and a block ending on a comma can be followed by one.
#
# Every close that forces the browser to break the paragraph.  An INLINE styler
# must never be here: after one, a blank line is an ordinary paragraph break in
# running prose, not a resumption, and suppressing it would join two paragraphs.
# That is why the label cannot be the test — STRIP covers `{{center|…}}` and
# `{{csc|…}}` alike, block and inline — and the marker can: a producer's own
# close says what it made.
#
# The 46 scan reads that validated the rule spanned all three shapes (GEOMETRY's
# table, MECHANICS' styled div, INTERPOLATION's margin div), so widening here is
# the same rule over the same evidence, not a new claim.  «/DIV» also closes the
# small-type family, where exactly ONE corpus site has both witnesses — a note
# that really does end mid-clause is a continuation like any other.
_BLOCK_CLOSES = ("«/CTR»", "«/TABLE»", "«/DIV»")
_SENTENCE_OPEN = (",", ";", ":")
_LEADING_BREAK = re.compile(r"^\n{2,}")
# TeX SPACING commands end in punctuation characters, and a displayed formula
# routinely ends with one: `H=4T^2, \mbox{ or } (2T)^2. \,` really ends on a full
# STOP, but its last character is the comma of `\,`.  Read that way the rule
# suppressed a paragraph break BALLISTICS wants (vol 3 p.273, "Thus, if the time
# of flight of a shell is 5 sec."), and none of the 46 scan reads happened to
# cover a `\,`-terminated formula — the corpus diff is what surfaced it.
_TEX_TAIL = re.compile(r"(?:\s|\\[,;:!>]|\\q?quad\b|\\thinspace\b|\\ )+$")
# Words that cannot begin an English sentence, so their clause began earlier.
# A lowercase opening says the same thing and is kept as a separate test, since
# mathematics resumes lowercase far more often than it resumes with a joiner.
_RESUMPTION_JOINER = re.compile(
    r"(?:where|wherein|whereby|whence|in which|of which|from which|to which|"
    r"by which|with which|which|who|whose|that|and|or|but|nor|so that|since|"
    r"because|thus|hence|therefore|while|whilst|when|if|though|although|unless|"
    r"until|being|giving|having|also)\b", re.IGNORECASE)


def _resumes_interrupted_sentence(raw: str, context) -> bool:
    """Is this run the rest of a sentence a display block cut in half?

    Reads the left neighbour's FINISHED marker, which is the only place the
    answer lives — the run itself cannot tell a paragraph break from a
    resumption, because the source spells both as a blank line.
    """
    if not _LEADING_BREAK.match(raw or ""):
        return False                       # no blank line: nothing to suppress
    prev = (getattr(context, "prev_marker", "") or "").rstrip()
    if not prev.endswith(_BLOCK_CLOSES):
        return False
    # `strip_marker_tokens` is the ONE way to read text through markers; it drops
    # delimiters and leaves content, so this sees the block's last PRINTED
    # character rather than the tail of its markup.
    printed = _TEX_TAIL.sub("", strip_marker_tokens(prev, ""))
    if printed[-1:] not in _SENTENCE_OPEN:
        return False
    head = raw.lstrip()
    return bool(_RESUMPTION_JOINER.match(head)) or head[:1].islower()


# ── A note ENDS a paragraph, so what follows one opens a new one ─────────────
#
# The other half of the same defect, in the opposite direction.  Small type
# means matter that carries LESS emphasis — a note, a bibliography, a run of
# statistics — and matter like that is never set inside a running sentence, so
# the prose after it starts a paragraph.  The source often supplies no blank
# line there and we then set it flush, which reads as though the note ran on
# into the text.
#
# 44 sites drawn at random were read against the scans: 40 indented, 4 not.  All
# four exceptions follow a displayed QUOTATION — verse in BLANK VERSE,
# ANTICLIMAX and BALLADS, a manuscript quotation in FREEMASONRY — which is
# quoted matter sitting INSIDE a paragraph, not a note ending one.  Quotation
# alone is not the discriminator (DERBY and CORPORATION resume after quotations
# and are correctly indented, and BALLADS p.266 has one of each in its two
# columns), so the guard is the same continuation test used above: matter that
# reads as the rest of a sentence is left alone.  That catches the one
# conspicuous exception (BLANK VERSE resumes lowercase, mid-clause); the rest
# begin new sentences, where a paragraph break that need not be there is a far
# milder fault than a broken clause.
_SMALL_TYPE_CSS = "font-size:83%"
_ONE_NEWLINE = re.compile(r"^\n(?!\n)")


def _closes_small_type(context) -> bool:
    """Did the left neighbour END a small-type block?

    Two shapes, because the source writes both.  A CONTAINED block is one
    element and carries its own style in its marker.  An unpaired half is its
    own element whose marker is a bare «/DIV» — that one is identified from its
    raw, through the same `_TEMPLATE_STYLE_WRAPPERS` registry the producers read,
    so "what counts as small type" keeps one owner.
    """
    marker = (getattr(context, "prev_marker", "") or "").rstrip()
    if not marker.endswith("«/DIV»"):
        return False
    if marker.startswith("«DIV[style:") and _SMALL_TYPE_CSS in marker[:80]:
        return True
    if marker != "«/DIV»":
        return False
    from wikikit.pipeline.stages.elements._tables import _TEMPLATE_STYLE_WRAPPERS
    m = _WRAP_HALF_NAME_RE.match(getattr(context, "prev_raw", "") or "")
    if not m:
        return False
    name = re.sub(r"\s+", " ", m.group(1).strip().lower())
    return (_TEMPLATE_STYLE_WRAPPERS.get(name) or {}).get("css") == _SMALL_TYPE_CSS


def _opens_paragraph_after_note(raw: str, context) -> bool:
    """Should this run open a paragraph the source did not mark?"""
    # EXACTLY ONE newline.  Two or more and the source already says paragraph;
    # NONE and the text runs on in the same line, which is not a resumption at
    # all — a crossing wrapper closes mid-line (`{{EB1911 fine print/e}} Z`
    # inside a still-open `<div>`) and opening a paragraph there would break
    # flowing text in half.
    if not _ONE_NEWLINE.match(raw or ""):
        return False
    if not _closes_small_type(context):
        return False
    head = (raw or "").lstrip()
    if not head:
        return False
    # THE GUARD.  Anything that reads as the rest of a sentence is left flush.
    return not (_RESUMPTION_JOINER.match(head) or head[:1].islower())


def _produce_body(raw, inner, context, inner_registry):
    """BODY producer — also the «\\n\\n producer».  The body run is the inert text
    between element markers; this producer turns a blank line into a paragraph-
    OPEN marker «P», then rejoins a word broken across a line/column wrap (the
    corpus dehyphenation map decides drop/keep/leave).

    «P» is open-only on purpose: the viewer maps «P»→`<p>` and the BROWSER
    auto-closes each `<p>` at the next `<p>` or at any block element — so
    paragraph-closing and block-break-out are the browser's native job, computed
    by nobody in this pipeline and needing no look-ahead.  A run with no blank
    line emits no «P» and simply rides inside whichever paragraph is open; the
    inline child placeholders it carries are still substituted by ``produce_tree``.

    Placed here, not in ``preprocess()``: preprocess runs BEFORE detect-boundaries
    and the walker, both of which read raw `\\n\\n`; swapping it there blinds them.
    By the time the body producer runs, every `\\n\\n`-dependent stage is done.
    """
    # A sentence the previous display block interrupted resumes FLUSH, so its
    # leading blank line is not a paragraph break and must not become «P».  Drop
    # it to a single `\n`, which the run below resolves to a space: the text then
    # rides inside the open paragraph, exactly as a run that never had a blank
    # line does.  Decided here because this producer owns the `\n\n` → «P» rule;
    # nothing downstream is touched, and the CSS already leaves un-`<p>`-wrapped
    # body text un-indented.  A literal `<p>` below is NOT suppressed: there the
    # source states the break outright instead of leaving it to a blank line.
    if _resumes_interrupted_sentence(raw, context):
        raw = _LEADING_BREAK.sub("\n", raw, count=1)
    elif _opens_paragraph_after_note(raw, context):
        # Spelled as a blank line rather than a «P» so this producer keeps ONE
        # emission point for the marker: the run below still does the converting.
        # The guard has already established a single leading newline, so this
        # makes it a pair and nothing else moves.
        raw = "\n" + raw
    # A literal `<p>` IS a paragraph break, exactly like the blank line below — the
    # source writes both (GENESIS/CLIMATE prose, CONTINUED FRACTIONS' matrix-cell
    # `<p>a</p><p>-1</p>` stack).  Recognize it into the SAME «P» so it never rides
    # through as escaped `&lt;p&gt;` text; the `</p>` close is dropped because «P» is
    # open-only (the browser auto-closes).  A STYLED `<p style=…>` never reaches here
    # — the walker already lifted it to HTML_STYLE; only the bare / `class=` forms
    # fall through to body text.
    raw = re.sub(r"</p\s*>", "", raw)
    raw = re.sub(r"<p\b[^>]*>", "«P»", raw)
    # Resolve the single `\n` BY CONTEXT — the one fact the body producer needs,
    # threaded in as its parent's label.  A `\n` is ambiguous alone: inside a poem it
    # is a verse LINE BREAK, everywhere else a prose SOFT-WRAP.  Same pipeline either
    # way — a paragraph break becomes «P», then dehyphenate (the corpus map decides
    # join/keep, and it applies to verse wraps too: `Cow-\nsheds`→`Cowsheds`) — and
    # ONLY the leftover single `\n` differs: «BR» under a POEM/PPOEM parent, else a
    # space.  Nothing raw leaks; the render sees only «BR» / «P» / spaces.
    out = _dehyphenate(re.sub(r"\n{2,}", "«P»", raw))
    sep = "«BR»" if context.parent_label in ("POEM", "PPOEM") else " "
    from wikikit.pipeline.stages.elements._link import _LINK_LABELS
    if context.parent_label in _LINK_LABELS:
        # Inside a link the reference is made already, its cue with it: NILE's
        # "{{lkpl|Grant, James Augustus|J. A. Grant (''q.v.''),}}".
        return out.replace("\n", sep)
    before = getattr(context, "prev_marker", "") or ""
    return _stamp_section_headings(
        _stamp_see_windows(_stamp_qv_windows(out.replace("\n", sep), before)), before)


# A `(q.v.)` site: EB's own cue that the preceding words name an EB article.
# The producer stamps the TOTAL prose window back to the nearest boundary —
# a marker, an element placeholder, clause punctuation, a pipe — as an
# UNASSERTED-extent reference `«LN[w]:window|window«/LN»`; the 5.4 resolver
# picks the extent against the title index (suffix cuts, tier-major) and the
# bake splits the display there.  Recognition is DUMB and local: find the
# literal token, grab the span.  No capitalization walk, no stop-word list —
# extent selection is disambiguation and lives in the resolver
# ([[feedback_fill_dumb_fish_smart]]; J7 of docs/sweeper_removal.md).
# A `(q.v.)` directly after a link («/LN» is a boundary char) gets no stamp —
# a linked reference is already asserted, and the cue is just prose.
#
# ITALICS ARE THE BOOK'S DRESS, not part of the reference: the cue is found
# set "(q.v.)", "(''q.v.'')", "(''q.v''.)" or "''(q.v.)''", and the name before
# it plain or in italics ("''Landsknechte'' (''q.v.'')", stamped inside them).
# Requiring the plain cue left every proofread page's references unlinked where
# Wikisource had not linked them (SCEPTICISM's Joseph Glanvill, 2026-12-26).
#
# The cue is found first and the window read back from it: a pattern that
# opens with the window tries 80 characters at every place in the book.
_QV_CUE_RE = re.compile(
    r"(?:«/I»)?\s*(?:«I»)?\((?:«I»)?q\.\s?v(?:\.«/I»|«/I»\.|\.)\)(?:«/I»)?")
_QV_WINDOW_RE = re.compile(r"[^«»\x01\x03|.;:!?()\n]{1,80}\Z")
# AFTER A LINK the reference is already made, and what stands between it and the
# cue belongs to it: "«LN…»acid«/LN»s (q.v.)", "«LN…»Lapp«/LN» tribe", "«LN…»Raymund
# «/LN» of Antioch", "«LN…»René«/LN», duke of Lorraine".  Stamped, those bound S,
# TRIBE, ANTIOCH and LORRAINE.  Only a further name is a reference of its own:
# "«LN…»Anu«/LN», Bel and Ea (q.v.)", "«LN…»vipers«/LN» and cobras".
# So does a section named after a colon: "«LN…»Greece«/LN»: ''History'' (q.v.)" is
# GREECE at its History, not the article HISTORY.
_QV_LINKED_BEFORE_RE = re.compile(r"«/LN»(?:«/[A-Z]+»)*(?::\s*(?:«I»)?)?\Z")
_QV_FURTHER_NAME_RE = re.compile(r"\s*(?:and|or)\s|\s*,(?!\s*(?:[\w'’-]+\s+){1,2}of\s)")


def _stamp_qv_windows(text: str, prev_marker: str = "") -> str:
    """`prev_marker`: what stands before this run — a link, as often as not,
    for a link is an element of its own and the run begins after it."""
    out, at = [], 0
    for cue in _QV_CUE_RE.finditer(text):
        m = _QV_WINDOW_RE.search(text, max(at, cue.start() - 80), cue.start())
        window = m.group(0).strip() if m else ""
        if not re.search(r"\w", window):          # nothing to reference
            continue
        before = text[at:m.start()] if at else prev_marker + text[:m.start()]
        if (_QV_LINKED_BEFORE_RE.search(before)
                and not _QV_FURTHER_NAME_RE.match(m.group(0))):
            continue
        start = text.index(window, m.start())
        end = start + len(window)
        out += [text[at:start], f"«LN[w]:{window}|{window}«/LN»", text[end:cue.end()]]
        at = cue.end()
    return "".join(out) + text[at:]


# A see/cf/compare cue: an EDITORIAL pointer whose window runs FORWARD.  Same
# dumb-total discipline as the (q.v.) stamp — literal cue token, clause-bounded
# window — with two lexical gates the old extractor's armor is reduced to:
#   * the window must start with a CAPITAL (every old pattern required it; the
#     verb "see" in running prose points at lowercase clauses);
#   * an enumerated window splits into segments on `,` / ` and ` — each
#     capital-led segment is its own reference ("(See Mechanics and
#     Hodograph.)" → two stamps).
# «I» being a boundary char gives the bibliographic gate for free: a cited work
# is italicized, so "See «I»Geschichte…«/I»" yields an empty window — no stamp.
# The see stamp runs AFTER the (q.v.) stamp, whose markers are boundaries here.
# Kind [see] / [see_also] carries the UNTRUSTED abstain-default policy
# (`resolve_see`: substantial tight match + shared source-topic, else strip).
_SEE_STAMP_RE = re.compile(
    r"\b(?P<cue>[Ss]ee\s+also|[Ss]ee|[Cc]f\.|[Cc]ompare)(?P<gap>\s+)"
    r"(?P<lead>(?:the\s+)?(?:articles?\s+(?:on\s+)?)?)"
    r"(?P<win>[^«»\x01\x03|.;:!?()\n]{1,80})")
_SEE_SEG_SPLIT_RE = re.compile(r"(,|\s+and\s+)")
# A window ending at a period that a chapter or section number follows is a
# CITATION, its last words an abbreviated author or book: "cf. Herod. vi. 49"
# (Herodotus, linked to HEROD 17 times), "cf. John vii. 20" (the Gospel, linked
# to Pope JOHN VII), "cf. Dan. vii. 8", "cf. Eccles. xii. 5" — 2026-11-01.  The
# window stops at the period, so only what follows it tells; that segment is
# not a reference.
_SEE_CITED_AFTER_RE = re.compile(r"\.\s+(?:[ivxlcdm]+\.|\d)")
# The same cue, ending the LEFT NEIGHBOUR of a small-capitals styler: the book
# prints a cross-reference's NAME in small capitals ("see {{sc|Hydromechanics}}"),
# which the walker produces as its own element — so the window above, which
# sees one text run, never meets the name (131 such on 91 articles went
# unlinked).  The small-caps producer reads this off `ctx.prev_marker`.
#
# The book points at an article with more words than "see": "the article
# PROJECTION", "treated under ELEMENT", "(q.v. under …)".  A NAME IN SMALL
# CAPITALS after one of them is the same printed cross-reference — the small
# capitals are the book's mark, the cue only says which way it points — so
# these are cues here, and only here: in plain text ("The article was
# manufactured …") the see-window above keeps to "see" / "cf." / "compare".
# Of the links Wikisource's editors put on the supplied pages, 42 were such
# names, behind cues this did not know (2026-10-11).
_SEE_CUE_BEFORE_RE = re.compile(
    r"\b(?P<cue>[Ss]ee\s+also|[Ss]ee|[Cc]f\.|[Cc]ompare|q\.\s?v\.(?:\s+under)?"
    r"|(?:[Tt]he|[Oo]ur)(?=\s+articles?\b)"
    r"|(?:treated|discussed|described|dealt\s+with|given|considered|noticed|explained|"
    r"mentioned|further|also|fully)\s+(?:under|in))\s+"
    r"(?:the\s+)?(?:articles?\s+(?:on\s+)?)?$")
# An enumeration's separator, and a small-caps name stamped just before it —
# a semicolon too: "see ARTIODACTYLA; HIPPOPOTAMUS; PECCARY".
_SEE_ENUM_SEP_RE = re.compile(r"[,;]\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+")
_SEE_NAME_STAMPED_RE = re.compile(r"«SC»«LN\[(?P<kind>see|see_also)\]:[^«]*«/LN»«/SC»$")


def _book_cites_its_own_way() -> bool:
    """Does the book state its references in a form of its own
    (`Corpus.cited_names`)?  Its "see" and "compare" are then prose: they cite
    authors ("see Fabricius, ''Biblioth. Gr.''" is no Roman consul)."""
    from wikikit.corpora import current_corpus
    return current_corpus().cited_names is not None


def _stamp_see_windows(text: str) -> str:
    if _book_cites_its_own_way():
        return text

    def _stamp(m: re.Match) -> str:
        win = m.group("win")
        if not win or not win[:1].isupper():
            return m.group(0)
        kind = "see_also" if "also" in m.group("cue").lower() else "see"
        segs = _SEE_SEG_SPLIT_RE.split(win)
        cited = _SEE_CITED_AFTER_RE.match(m.string, m.end()) is not None
        parts = []
        for i, seg in enumerate(segs):
            s = seg.strip()
            if (_SEE_SEG_SPLIT_RE.fullmatch(seg) or len(s) < 3
                    or not s[:1].isupper() or (cited and i == len(segs) - 1)):
                parts.append(seg)                  # separator / non-reference
                continue
            lead = seg[:len(seg) - len(seg.lstrip())]
            tail = seg[len(seg.rstrip()):]
            parts.append(f"{lead}«LN[{kind}]:{s}|{s}«/LN»{tail}")
        return (m.group("cue") + m.group("gap") + m.group("lead")
                + "".join(parts))
    return _SEE_STAMP_RE.sub(_stamp, text)


# The book names a SECTION of the article it points at by printing the heading
# in italics after the name: "see MEXICO: History", "see Ethiopia, The Axumite
# Kingdom", "Geometry, § Analytical".  Wikisource's editors linked some of these
# to the section (Spain#History, 197) and most not (438, 2026-11-01), and the
# SEE stamps above take only the name.  So the heading is stamped too, as a
# `«LN[sec]:Name#Heading|Heading«/LN»` inside its italics: a section of what
# the name binds, never a reference of its own — the export binds it only to a
# heading of that article, else it strips, so a cited book after an author's
# name ("Migne, Patrologia Latina") stays prose.  The name is a see stamp or a
# link of the source's, the one before it in this run or the left neighbour
# (a name in small capitals is its own element); a name the source already
# linked to a section ("Spain#History") carries its section and is passed.
_SECT_NAME_RE = re.compile(
    r"«LN(?:\[(?:see|see_also)\])?:(?P<target>[^|«#]+)\|[^«]*«/LN»(?:«/SC»)?")
_SECT_NAME_LEFT_RE = re.compile(_SECT_NAME_RE.pattern + "$")
_SECT_HEAD_RE = re.compile(
    r"(?P<sep>\s*(?:[:,]\s*(?:§\s*)?|§\s*))«I»(?P<head>[^«»\x01\x03|#]{1,60})«/I»")


def _stamp_section_headings(text: str, prev_marker: str = "") -> str:
    def _head(target: str, at: int):
        h = _SECT_HEAD_RE.match(text, at)
        if h is None or not h.group("head")[:1].isupper():
            return None
        head = h.group("head")
        return h, (f"{h.group('sep')}«I»"
                   + ln_marker(f"{target.strip()}#{head.rstrip(' .')}", head, kind="sec")
                   + "«/I»")
    out, i = [], 0
    left = _SECT_NAME_LEFT_RE.search(prev_marker or "")
    if left is not None:
        got = _head(left.group("target"), 0)
        if got:
            out.append(got[1])
            i = got[0].end()
    for m in _SECT_NAME_RE.finditer(text, i):
        got = _head(m.group("target"), m.end())
        if got:
            out.append(text[i:m.end()] + got[1])
            i = got[0].end()
    return "".join(out) + text[i:]


# A paragraph that is nothing but one placeholder.  The anchoring is this
# caller's business; the TOKEN is the registry's.
_CTR_PURE_PH_RE = re.compile(rf"^\s*{PLACEHOLDER_RE.pattern}\s*$")


def _center_wrap(text: str, registry=None) -> str:
    """Wrap each paragraph of centred content in «CTR».

    A paragraph that is one SELF-PLACED block — a table or a figure, which the
    viewer already gives `width:100%` — stays unwrapped, because «CTR» renders as
    `text-align:center` and on a full-width box that centres its CELL TEXT rather
    than the box.  That exemption is the reason this function exists.

    IT USED TO EXEMPT ANY LONE PLACEHOLDER, which is a different set entirely.
    Once CENTER became a composite, prose inside a wrapper collapses to a single
    BODY placeholder too — and prose does not centre itself — so the exemption
    swallowed the very case it was meant to serve.  Measured over the corpus by
    processing each wrapper with and against its own content: **108 of 483
    centring wrappers changed nothing at all** — 57 BODY, 13 STRIP, 12 nested
    CENTER, 11 POEM, 10 IMAGE, 3 MATH, 2 HTML_STYLE — while not one TABLE or
    FIGURE was among them, so the intended exemption was never firing and only
    the unintended one was.  ALGEBRA shows two consecutive displayed equations,
    both wrapped in `{{c/s}}…{{c/e}}`, one centred and the next flush left.

    So the test is now the LABEL, which is what "centres itself" was always about
    ([[feedback_classifier_returns_only_label]]).  `TABLE_LABELS` is that set and
    the registry already owns it — note it is NOT `BLOCK_LABELS`, which adds
    POEM: centred verse is the whole point of `{{center block/s}}<poem>`.

    THE EXEMPTION CURRENTLY MATCHES NOTHING, and that is recorded here so nobody
    reads it as load-bearing: measured over all 483 wrappers, the lone-placeholder
    paragraphs are 57 BODY / 13 STRIP / 12 CENTER / 11 POEM / 10 IMAGE / 3 MATH /
    2 HTML_STYLE and not one TABLE.  A table never qualifies because the newlines
    around it become BODY siblings, so its paragraph holds three placeholders, not
    one.  It stays because the rule it states is true about the render — a
    `width:100%` box under `text-align:center` centres its cell text, not itself —
    and a correctness guard is not dead merely because today's corpus never trips it.
    """
    from wikikit.pipeline.stages.elements._registry import TABLE_LABELS
    content = text.strip()
    if not content:
        return ""
    out: list[str] = []
    for p in re.split(r"\n\n+", content):
        p = p.strip()
        if not p:
            continue
        out.append(p if _is_self_placed(p, registry, TABLE_LABELS)
                   else f"«CTR»{p}«/CTR»")
    return "\n\n".join(out)


def _is_self_placed(par: str, registry, self_placed) -> bool:
    """Is this paragraph exactly one child that already places its own box?

    Without a registry there is no label to read, so nothing is exempt — the
    honest default, since wrapping a box that centres itself is a smaller error
    than dropping the centring the source asked for.
    """
    if not _CTR_PURE_PH_RE.match(par) or registry is None:
        return False
    labels = getattr(registry, "labels", None)
    if not labels:
        return False
    return labels.get(par.strip(), "") in self_placed


def _process_center(raw, inner, context, inner_registry):
    """CENTER paired-wrapper (`{{NAME/s}}…{{NAME/e}}`) → the marker for NAME's
    styler, dispatched on the wrapper name via the shared `_TEMPLATE_STYLE_WRAPPERS`
    registry (the SAME registry the pipe form uses — one styler, two spellings):

      * centring family (`c`/`block center`/`center block` → «CTR») keeps the
        paragraph-wise `_center_wrap` (byte-identical to before);
      * a non-centring block styler (`fine block`/`EB1911 fine print`/`smaller
        block` → font-size) wraps the inner in ONE `style_block` div.

    CENTER is a COMPOSITE now (un-leafed): the classifier already recursed our inner
    into `inner_registry` and produced each child, and `inner` is the placeholderized
    inner_text (block children still bare `\\x03ELEM\\x03` placeholders, so
    `_center_wrap`'s `_CTR_PURE_PH_RE` sees them).  We just wrap; the framework
    substitutes the child markers into our output afterward.  The former produce-time
    re-walk — `classify_article` + `produce_tree` + a hand-rolled
    `substitute_top_level_markers` reaching UNDER the recursion boundary — is
    deleted; `classify_article` no longer re-enters here, so it runs once per article
    and a heading inside a centered block is a real node in the one tree."""
    from wikikit.pipeline.stages.elements._tables import (
        _TEMPLATE_STYLE_WRAPPERS, style_block)
    # The opener may carry an ARGUMENT — `{{left margin/s|3.2em}}` states the
    # width of the indent it opens — so the name run stops at `/` or `|` and the
    # arg is captured rather than blocking the match.
    m = re.match(r"^\s*\{\{\s*([^{}/|]*?)\s*/s\s*(?:\|([^{}]*))?\}\}",
                 raw, re.IGNORECASE)
    name = re.sub(r"\s+", " ", m.group(1).strip().lower()) if m else ""
    arg = (m.group(2) or "").strip() if m else ""
    spec = _TEMPLATE_STYLE_WRAPPERS.get(name)
    if spec and spec.get("css_args"):
        # The wrapper states its CSS through ARGUMENTS rather than a fixed rule:
        # `{{ti/s|1em}}` is `text-indent:1em`, `{{dent/s|11em|0em}}` is
        # `margin-left:11em; text-indent:0em`.  The spec names the properties in
        # positional order; a missing argument simply drops its declaration, so a
        # bare `{{dent/s}}` carries nothing rather than inventing a width.
        vals = [v.strip() for v in arg.split("|")] if arg else []
        rules = [f"{prop}:{vals[i]}" for i, prop in enumerate(spec["css_args"])
                 if i < len(vals) and vals[i]]
        if not rules and spec.get("arg_default"):
            rules = [f"{spec['css_args'][0]}:{spec['arg_default']}"]
        if rules:
            return style_block(inner.strip(), css="; ".join(rules),
                               tag=spec.get("tag", "DIV"))
        return inner.strip()
    if spec and spec.get("css") and not spec.get("ctr"):
        return style_block(inner.strip(), css=spec["css"], tag=spec.get("tag", "DIV"))
    return _center_wrap(inner, inner_registry)   # centring family


_WRAP_HALF_NAME_RE = re.compile(r"^\{\{\s*([^{}/|]*?)\s*/[se]\s*\}\}",
                                re.IGNORECASE)


def _process_wrap_half(raw, opening):
    """WRAP_OPEN / WRAP_CLOSE — ONE half of a `{{NAME/s}}`…`{{NAME/e}}` styler whose
    partner the source never wrote.

    The style comes from the SAME `_TEMPLATE_STYLE_WRAPPERS` registry `_process_center`
    reads, so a wrapper spells its CSS one way whether or not it happened to close
    [[feedback_tune_dont_fork]] — centring family → «CTR»/«/CTR», small-type family →
    «DIV[style:font-size:83%]»/«/DIV».

    We emit the half and stop.  The source states where the styling STARTS and nothing
    else; choosing an end — the next page break, the next wrapper, the end of the
    paragraph — would invent structure the source never gave, and it would be
    indistinguishable afterwards from an end the source really wrote.  So the half
    rides, the render pairs markers independently, and `_contain` closes the fragment
    at the body boundary so it can neither escape nor be dropped.  The visible
    consequence IS the defect, which is what makes it findable and correctable per
    article in `data/corrections.json` [[feedback_honesty_surface_failures]]."""
    from wikikit.pipeline.stages.elements._tables import _TEMPLATE_STYLE_WRAPPERS
    m = _WRAP_HALF_NAME_RE.match(raw)
    name = re.sub(r"\s+", " ", m.group(1).strip().lower()) if m else ""
    spec = _TEMPLATE_STYLE_WRAPPERS.get(name)
    if not spec:
        # TWO LISTS USED TO DISAGREE HERE, and which one won depended on whether
        # the half happened to carry an argument.  `_SPACER_NAMES` declares a set
        # of halves content-less ("a bare `/s`/`/e` control marker with no
        # content → nothing") — but the classifier's `_WRAP_HALF_RE` allows no
        # argument, so `{{outdent/s|2}}` fell past it to SPACER and vanished
        # while the argument-less `{{outdent/e}}` was claimed here and carried
        # raw.  One pair, two answers.  Ask the SPACER vocabulary before leaking:
        # a name IT owns renders to nothing on both halves.
        from wikikit.pipeline.stages.elements._spacer import _SPACER_NAMES
        half = "s" if opening else "e"
        if f"{name}/{half}" in _SPACER_NAMES:
            return ""
        return raw                                # genuinely unknown — carry raw
    if spec.get("ctr"):
        return "«CTR»" if opening else "«/CTR»"
    tag = spec.get("tag", "DIV")
    return f"«{tag}[style:{spec['css']}]»" if opening else f"«/{tag}»"


# The figure constructs, each with the placement ITS OWN template gives it.  Read
# from the templates on en.wikisource, not assumed — they do not agree:
#
#   {{img float}}  `{{#switch:{{{align|right}}}` — a float, default RIGHT.  We
#                  emit LEFT for the align-less ones deliberately: the scans put
#                  122 of the 227 on the left and only 105 on the right, so the
#                  template's default is wrong about the book more often than
#                  not.  data/img_float_align.json is the per-figure record.
#   {{figure}}     `float:{{{position|left}}}` — a float, default LEFT.
#   {{FI}}         redirects to {{FreedImg}}, whose stylesheet has NO float at
#                  all: `.wst-freedimg { margin: .40em auto; text-align:center }`
#                  is a CENTRED BLOCK.  Its instances here are full-width maps
#                  (France1911topo at 810px, North America at 600px); floating
#                  one to a side is simply not what the source asks for.
#
#   {{Css image crop}}  a figure, captioned by its `Description`, floats at
#                  its `Location` = left | right (our pages say so for a figure
#                  the print sets with type beside it: `wikikit.scan.transcribe`).
#                  Uncaptioned, it stands where it is, `Location` or not:
#                  Wikisource's EB1911 pages state left/right on 6 uncaptioned
#                  crops, the ALPHABET plate's (vol 1 p. 772) in table cells over
#                  a `<br>` and a centred caption — floated, the caption would
#                  climb beside the image.
#
# Anything NOT listed (a bare `[[File:]]` glyph, any other crop, a raw image) is
# inline where it stands.  `align` alone cannot make this call: an `{{img float}}`
# stating no align looks exactly like a bare `[[File:]]` by the time we see it.
_FIGURE_PLACEMENT = (
    (re.compile(r"\{\{\s*(?:img float|figure)\s*\|", re.IGNORECASE), "left"),
    (re.compile(r"\{\{\s*FI\s*\|", re.IGNORECASE), "center"),
)
CSS_IMAGE_CROP = re.compile(r"\{\{\s*Css\s+image\s+crop\b", re.IGNORECASE)


def _crop_params(raw):
    """A `{{Css image crop}}`'s named parameters, split at its own pipes only
    (a `Description` holds templates: `{{sc|Fig.}} 30.`)."""
    from wikikit.wikitext import split_top_pipes
    inner = re.sub(r"\}\}\s*$", "", CSS_IMAGE_CROP.sub("", raw.strip(), count=1))
    params: dict[str, str] = {}
    for part in split_top_pipes(inner):
        k, eq, v = part.partition("=")
        if eq:
            params[k.strip().lower()] = v.strip()
    return params


def _crop_side(params):
    """The side a crop floats to: its `Location`, when it is a figure (captioned)."""
    side = params.get("location", "").lower()
    return side if side in ("left", "right") and params.get("description") else None


#: The page width a crop's `cWidth` is read against: the scale (`bSize`) nearly
#: every EB1911 crop is cut at, and at which a column is about the site's own.
CROP_PAGE_PX = 1200


def _crop_width(params):
    """A floated crop's width in pixels: its `cWidth` (the template displays
    it so wide), on a page `CROP_PAGE_PX` wide.  The crop's file is cut about
    1.6 times larger, and shown at that size a float took two thirds of the
    column where the print gives it two fifths, the text squeezed beside it
    (SOUND p. 457's Fig. 41: 496px of 590, printed at 0.52).  At its width
    the floats measure 0.12-0.62 of the column, each as printed; the one cut
    at another scale (vol 25 p. 845, `bSize` 820) is read at 1200."""
    from wikikit.pipeline.stages.elements._image import _CROP_GEOM
    try:
        width = int(params.get("cwidth", ""))
        page = int(params.get("bsize") or dict(_CROP_GEOM)["bSize"])   # the template's default
    except ValueError:
        return None
    return round(width * CROP_PAGE_PX / page) if width > 0 and page > 0 else None


def _figure_placement(raw):
    """The construct's own default placement, or None if it is not a figure."""
    stripped = raw.strip()
    for pattern, placement in _FIGURE_PLACEMENT:
        if pattern.match(stripped):
            return placement
    if CSS_IMAGE_CROP.match(stripped):
        return _crop_side(_crop_params(stripped))
    return None


def _parse_image(raw):
    """Every image spelling → ``(filename, width, align, caption_raw)`` — the ONE parse.
    ``caption_raw`` is "" unless the wrapper glued a caption INSIDE it: a `thumb`/`frame`
    trailing positional, a `cap=`, or a `caption=`.  Filename derivation is per-spelling
    (bracket / crop-hash / raw-djvu-ref / named param); width & align ride the leaf."""
    from wikikit.pipeline.stages.elements._image import (
        djvu_crop_filename, _parse_crop_param, _RAW_IMAGE_ARG_RE, scan_page_ref,
        _img_bracket_meta, _thumb_caption_raw)
    tmpl = raw.strip()
    if tmpl.startswith("[["):                        # [[File:…]] — caption only if thumb/frame
        fn, width, align = _img_bracket_meta(tmpl)
        return fn, width, align, _thumb_caption_raw(raw)
    if CSS_IMAGE_CROP.match(tmpl):                            # DjVu crop — caption = its Description
        fn = djvu_crop_filename(tmpl)
        if fn is None:
            img = _parse_crop_param(tmpl, "Image")
            fn = img.replace(" ", "_") if img else ""
        params = _crop_params(tmpl)
        side = _crop_side(params)
        return fn, _crop_width(params) if side else None, side, params.get("description", "")
    if re.match(r"\{\{\s*plain image with caption\s*\|", tmpl, re.IGNORECASE):
        from wikikit.wikitext import split_top_pipes
        inner = re.sub(r"\}\}\s*$", "", re.sub(
            r"^\s*\{\{\s*plain image with caption\s*\|", "", raw, flags=re.IGNORECASE))
        params: dict[str, str] = {}
        for part in split_top_pipes(inner):
            k, eq, v = part.partition("=")
            if eq:
                params[k.strip().lower()] = v.strip()
        fn = re.sub(r"^\s*(?:File|Image):\s*", "", params.get("image", ""), flags=re.IGNORECASE)
        wm = re.match(r"(\d+)", params.get("width", ""))
        return (fn, int(wm.group(1)) if wm else None,
                params.get("align") or None, params.get("caption", ""))
    if _figure_placement(tmpl):
        from wikikit.parsers import img_float as _imgf
        inner = tmpl[2:-2] if tmpl.startswith("{{") and tmpl.endswith("}}") else tmpl
        parsed = _imgf.parse(inner)
        if parsed is None:
            return "", None, None, ""
        return parsed.filename, parsed.width, parsed.align, parsed.caption or ""
    m = _RAW_IMAGE_ARG_RE.match(tmpl)                # {{raw image|…}} — no caption
    if m:
        arg = m.group(1).strip()
        dref = scan_page_ref(arg)
        fn = f"djvu_vol{dref[0]:02d}_page{dref[1]:04d}.jpg" if dref else arg
        return fn, None, None, ""
    return "", None, None, ""


def _process_image(raw, inner, context, inner_registry):
    """The ONE image producer.  An image is a pure LEAF; a caption — if the wrapper glued
    one on — rides with it as ONE inline-float unit.  The figure floats to the side (prose
    wraps it) at the placement the source chose via `align` — default LEFT, as `img float`
    always did; `align=center` is a centred block instead.  The caption sits centred directly
    below the plate (`text-align:center`).  Never folded into the marker's alt slot (that
    hides it), never a synthesized `<table>` — a figure is not tabular, and the old figtable's
    only real jobs (float + shrink-to-image-width) a floated span does natively.  Every
    spelling (bare `[[File:]]`, `{{Css image crop}}`, `{{raw image}}`, `thumb`/`frame`,
    `{{plain image with caption}}`, `{{img float|figure|FI}}`) funnels through one parse
    (`_parse_image`) and this one emit.

    The CAPTION is a COMPOSITE child: `_classify_image_composite` decomposed `caption_raw`
    into child nodes, so a caption's links / stylers / footnotes are REAL nodes in the one
    tree (not a produce-time re-`process_elements`).  We substitute their markers into `inner`
    for `cap`; the fn / width / align are re-parsed from raw (a pure leaf parse)."""
    from wikikit.pipeline.stages.elements._image import build_img_marker
    fn, width, align, caption_raw = _parse_image(raw)
    if not fn:
        return ""
    cap = inner
    if inner_registry is not None:
        cap = substitute_children(cap, inner_registry)
    cap = cap.strip()
    placement = _figure_placement(raw)
    if not cap and placement is None:
        # An image in running text is not a figure: a bare `[[File:]]` glyph must stay
        # INLINE.  It still carries its own `align` on the marker.
        return build_img_marker(fn, align=align, width=width)
    # Captioned figure: image + caption as ONE inline-float unit.  The span is inline-LEVEL,
    # so it floats INSIDE the paragraph and the prose wraps it — no `<p>`-breaking block.  A
    # floated span shrink-wraps to its content (the plate), so the caption stays snug at the
    # image width even with no explicit width — exactly what the figtable's `<table>` gave.
    leaf = build_img_marker(fn, width=width)
    w = f";width:{width}px" if width else ""
    # The source's own `align` first; then the CONSTRUCT's default, which differs per
    # template (see `_FIGURE_PLACEMENT`); `left` only for the captioned non-figure
    # spellings (`[[File:…|thumb|caption]]`) that reach here, whose behaviour is unchanged.
    # A crop floats only where its `Location` says so (`_figure_placement`):
    # one captioned and set centre, or nowhere, is a centred block.
    align = align or placement or ("center" if CSS_IMAGE_CROP.match(raw.strip()) else "left")
    box = (f"display:block;margin-left:auto;margin-right:auto{w}"
           if align == "center" else f"float:{align}{w}")
    # Through `styled_marker`, the ONE styled-wrapper marker — spelling the
    # `«SPAN[style:…]»…«/SPAN»` template here made it a second implementation of
    # the wrapper the `<span>` producer already owns.
    from wikikit.pipeline.stages.elements._tables import br_stack, styled_marker
    if not cap:
        # A CAPTIONLESS figure still takes its placement.  This used to return the bare
        # leaf, so the marker carried `align` and nothing ever rendered it: 58 instances
        # sat inline in the prose with the source's placement silently dropped — 18 of
        # them stating `align` outright, where we ignored an instruction, not a default.
        # The placement is the construct's whole point; only the caption row is optional.
        return styled_marker("SPAN", box, leaf)
    return styled_marker("SPAN", f"{box};text-align:center", br_stack(leaf, cap))


# LB / CITE producers folded into the peel/recurse/wrap mechanism (`_PR_WRAP` rows
# `_wrap_lb` / `_wrap_italic`); the bespoke functions are gone.


def _process_nowiki(raw):
    """`<nowiki>X</nowiki>` → X verbatim: drop the wiki-escape tags, keep the
    literal inner.  Lifted as a walker element (the walker already treats
    `<nowiki>` opaque) so the inner — which may hold a `|` that nowiki exists to
    protect from cell/template splitting — is placeholdered BEFORE structural
    parsing and never re-exposed.  This is why it is NOT a preprocess unwrap,
    which would re-expose that `|` to the walker."""
    inner = re.sub(r"^\s*<nowiki>", "", raw, flags=re.IGNORECASE)
    return re.sub(r"</nowiki>\s*$", "", inner, flags=re.IGNORECASE)




def _process_coordinates(inner):
    """`{{EB1911 Coordinates|D|M[|S]|H}}` OR `{{11co|D|[M|]H}}` (one lat OR lon) → `D°M′[S″]H`.
    Real place data the old body-text handler used to format and which then leaked raw.  ONE
    producer for both templates (the `11co` fork was historical, spaced `D° M′ H`; unified to the
    no-space form — the format is ours, not the source's, so there's nothing to preserve).  The
    trailing N/S/E/W is the hemisphere; the leading numerics are degrees/minutes/seconds (2-arg
    form `D|M` carries no hemisphere).  `inner` includes the template name as `parts[0]`, dropped
    below, so `EB1911 Coordinates` / `11co` both parse identically."""
    parts = [p.strip() for p in inner.split("|")]
    args = [p for p in parts[1:] if p and "=" not in p]  # drop name + named params
    if not args:
        return ""
    hemi = args[-1].upper() if args[-1].upper() in ("N", "S", "E", "W") else ""
    nums = args[:-1] if hemi else args
    syms = ("°", "′", "″")  # ° ′ ″
    body = "".join(f"{n}{syms[i]}" for i, n in enumerate(nums[:3]))
    return body + hemi


_SUB_MAP = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_SUP_MAP = str.maketrans("0123456789+-=()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾")
# Spans that `_process_subsup` must pass through untranslated: emitted markers
# (`«…»`) AND walker element placeholders (`\x03ELEM:N\x03`) — translating a
# placeholder's ID digits to sub/superscript breaks the outer marker substitution
# (INTERPOLATION's `δu²` over a fraction placeholder).
_MARKER_TOKEN_RE = re.compile(r"«[^«»]*»|\x03[^\x03]*\x03")


def _wrap_subsup(raw, body, ctx):
    """SUBSUP wrap (a `_PR_WRAP` row): `{{sub|x}}` / `{{sup|x}}` → Unicode subscript /
    superscript.  The slot is the recursed `body` — it can hold a walker element
    (STEAM_ENGINE's `{{sup|{{sfrac|1|n}}}}`), so flat runs translate to the Unicode digits/
    letters while element markers (`«…»`) pass through verbatim (their digits would else be
    mangled).  Bold/italic inside is dropped (it doesn't render in super/subscript).  Carries
    in every context — was body-text's `_convert_sub_sup`, which leaked inside math/centred."""
    m = re.match(r"\{\{\s*(sub|sups?)\s*\|(.*)\}\}\s*$", raw,
                 re.IGNORECASE | re.DOTALL)
    if not m:
        return raw
    table = _SUB_MAP if m.group(1).lower() == "sub" else _SUP_MAP   # sup / sups
    body = (body.replace("«B»", "").replace("«/B»", "")
                .replace("«I»", "").replace("«/I»", ""))
    out, last = [], 0
    for mk in _MARKER_TOKEN_RE.finditer(body):
        out.append(body[last:mk.start()].translate(table))
        out.append(mk.group(0))
        last = mk.end()
    out.append(body[last:].translate(table))
    return "".join(out)


# `<div …>` / `<p …>` / `<span …>` opener — captures (tag, attrs).  The matching
# close is found by the walker's one balanced matcher, so the producer peels the
# wrapper without a second balanced scanner.
_STYLED_OPEN_RE = re.compile(
    r"^\s*<(div|p|span|ins|bdo|small|big)\b([^>]*)>", re.IGNORECASE)


_FURNITURE_TITLE_RE = re.compile(
    r"\b(?:amended|corrected|changed|altered|emended|spel[lt]|transcribed)\s+from\b"
    r"|\bin\s+(?:the\s+)?original\b|\boriginally\b|\bsic\b|\bmisprint|\bmisspel"
    r"|\bshould\s+(?:be|read)\b"
    r"|\b(?:added|removed|inserted|deleted)\s+(?:the\s+|a\s+|missing\s+)?"
    r"(?:slash|quote|comma|space|hyphen|bracket|stop|point|colon|semicolon|apostrophe)"
    r"|\b(?:quote|comma|space|hyphen|bracket|slash|stop|point|colon)s?\s+"
    r"(?:added|removed|inserted|deleted)\b",
    re.IGNORECASE)


def _span_title_slot(raw):
    """The recursed slot (the PEEL side) of a `<span title="T">X</span>` — its content X, the
    `</span>` tail dropped.  A `<br>` rides through raw; the walker recognizes it as «BR» when
    this slot is re-walked."""
    from wikikit.pipeline.stages.elements._walker import _SPAN_TITLE_OPEN_RE
    sp = _SPAN_TITLE_OPEN_RE.match(raw)
    return re.sub(r"</span\s*>\s*$", "", raw[sp.end():], flags=re.IGNORECASE)


def _wrap_span_title(raw, body, ctx):
    """SPAN_TITLE wrap (a `_PR_WRAP` row): a `<span title="T">X</span>`.  A `title=` tooltip is
    a reader-facing gloss (a romanization, a translation, a retroactive death year) UNLESS it's
    transcription FURNITURE — a Wikisource note ABOUT the transcription ("amended from 'X'").
    Carry T as «SPAN[title:T]» (the HTML twin of {{tooltip}}) unless `_FURNITURE_TITLE_RE`
    matches; then drop the wrapper, keep the recursed X (`body`).  Re-promotes the gutted
    body-text `_handle_title_spans`.  [[feedback_when_in_doubt_carry]]"""
    from wikikit.pipeline.stages.elements._walker import _SPAN_TITLE_OPEN_RE
    sp = _SPAN_TITLE_OPEN_RE.match(raw)
    title = (sp.group("q") or sp.group("uq") or "").strip().replace(
        "]", "").replace("»", "")
    body = body.strip()
    if title and not _FURNITURE_TITLE_RE.search(title):
        return f"«SPAN[title:{title}]»{body}«/SPAN»"
    return body  # transcription furniture → drop the wrapper, keep the content


def _shoulder_peel(raw):
    """Peel a shoulder heading `{{EB1911 Shoulder Heading|[width=N|][align=…|]LABEL}}` → the
    clean LABEL to recurse.  The LABEL is the last POSITIONAL slot (named `width=`/`align=`
    params may TRAIL it — `{{…|'''Label'''.|align=right}}`).  Its margin-column-wrap `<br>`s are
    typographic FURNITURE — the narrow print margin forced a line break (often mid-word) we have
    the column width to unwrap — so they drop to a space HERE, on the raw label, BEFORE
    decomposition.  That ordering is load-bearing: the body producer's `_dehyphenate` must see the
    rejoined run to fuse a hyphen-split word (`Premonst-<br>ratensians` → `Premonstratensians`;
    `trans-<br>African` → `trans-African`, hyphen kept).  Dropping it post-decomposition (as a
    «BR» node the producer removes) splits the run at the break and defeats dehyphenation — so
    this is extraction, NOT a movable transform.  Called only by `_classify_shoulder_composite`."""
    from wikikit.pipeline.stages.elements._tables import _SHOULDER_HEADING_RE
    from wikikit.wikitext import split_top_pipes
    sh = _SHOULDER_HEADING_RE.match(raw)
    slots = split_top_pipes(re.sub(r"\}\}\s*$", "", raw[sh.end():]))
    positional = [g for g in slots if not re.match(r"\s*[A-Za-z][\w-]*\s*=", g)]
    label = (positional or slots)[-1]
    return re.sub(r"\s*<[Bb][Rr]\b[^>]*>\s*", " ", label)  # margin-wrap furniture → space


def process_shoulder(raw, inner, context, inner_registry):
    """SHOULDER producer (walker SHAPE_SHOULDER): a shoulder heading —
    `{{EB1911 Shoulder Heading|[width=N|]LABEL}}` / `…HeadingSmall` / `{{EB9 Margin Note}}`.

    A marginal SECTION label: emit «SH:slug»…«/SH» (what `detect_sections` keys on for the
    TOC).  `_classify_shoulder_composite` decomposed the LABEL into child nodes; we substitute
    their markers into `inner`, `.strip()`, mint the section slug off the assembled content
    (once, by the one slug function, exactly as «SEC» carries its slug), and wrap.  (The
    margin-wrap `<br>` was already dropped in `_shoulder_peel`, before decomposition, so
    `_dehyphenate` could span it — see there.)"""
    from wikikit.util.strings import (anchor_slug, section_slug,
                                         strip_markers)
    content = inner
    if inner_registry is not None:
        content = substitute_children(content, inner_registry)
    content = content.strip()
    # The insert's narrow measure wraps words the site's full margin doesn't:
    # a contiguous hyphen here is the insert's own line break, transcribed
    # joined ("Differenti-ation"), so the corpus vote applies contiguously —
    # BEFORE the slug is minted, so the anchor reads "differentiation-…".
    content = _dehyphenate(content, contiguous=True)
    bare = strip_markers(content)
    slug = anchor_slug(bare)
    # See `_section_anchors`: the old slug rides along as an «ANCHOR» so
    # existing `#section-…` links still land.
    legacy = section_slug(bare)
    from wikikit.pipeline.stages.elements._anchor import anchor_marker
    prefix = anchor_marker(legacy, bare) if legacy != slug else ""
    return prefix + f"«SH:{slug}»{content}«/SH»"


def _running_header_cells(raw):
    """Peel `{{rh|left|center|right}}` / `{{Running header|…}}` → its 3 cell raws (padded /
    truncated to exactly 3).  Shared so `_classify_running_header_composite` (classify each cell
    into child nodes) and the producer agree on the split — the RUNNING_HEADER twin of the
    other styler peels, but for THREE content regions (margin | centre | margin)."""
    from wikikit.pipeline.stages.elements._tables import _RUNNING_HEADER_RE
    from wikikit.wikitext import split_top_pipes
    rh = _RUNNING_HEADER_RE.match(raw)
    cells = split_top_pipes(re.sub(r"\}\}\s*$", "", raw[rh.end():]))
    return (cells + ["", "", ""])[:3]


def process_running_header(raw, inner, context, inner_registry):
    """RUNNING_HEADER producer: `{{rh|left|center|right}}` — a 3-column flex frame.  Body content,
    ~34 articles: displayed-equation layouts (margin connective/number | centred equation |
    equation number) and plate title bars (empty | centred title | plate number).

    `_classify_running_header_composite` DECOMPOSED the row into three CELL nodes; we read the
    three cell markers (each already its recursed content, in order) and REASSEMBLE the flex row
    so the centre stays centred between the margins.  No sentinel split — the cells are nodes."""
    left, center, right = (
        c.strip() for c in (_cell_markers(inner_registry) + ["", "", ""])[:3])
    return (
        "«DIV[style:display:flex;align-items:baseline]»"
        f"«SPAN[style:text-align:left]»{left}«/SPAN»"
        f"«SPAN[style:flex:1;text-align:center]»{center}«/SPAN»"
        f"«SPAN[style:text-align:right]»{right}«/SPAN»«/DIV»")


def _html_style_peel(raw):
    """Peel an HTML-form styler `<div|p|span|ins attrs>content</tag>` → (marker_tag, css,
    clean inner_raw).  Decode the opener's OWN `{{=}}` attr-escape (context-safe — an HTML
    opener has no named args, so `fold_cell_styles` sees `style="…"`, not `style{{=}}"…"`; the
    content `{{=}}` stays SPACER's post-walk job [[feedback_context_sensitive_is_producer]]),
    drop the walker-balanced close tag off the tail, and carry the wrapper's own top-level
    `<br>` as «BR» (a styled block's line breaks are meaningful).  Shared so `process_html_style`
    (marker_tag + css for the style shell) and `_classify_html_style_composite` (the clean inner
    to recurse into child nodes) peel one and the same way — the HTML twin of `_strip_peel`."""
    from wikikit.pipeline.stages.elements._table_fold import fold_cell_styles
    m = _STYLED_OPEN_RE.match(raw)
    if not m:
        return None
    tag = m.group(1).lower()
    attrs = re.sub(r"\{\{\s*=\s*\}\}", "=", m.group(2))
    # The close-tag strip must accept the same junk the walker's balanced
    # matcher accepted when it BOUNDED the span (`</small caps>`, SLOVENES) —
    # a closer the bounder consumed but this strip missed would survive into
    # the recursed inner and re-emit as a stray close mark.
    inner_raw = re.sub(rf"</{tag}\b[^>]*>\s*$", "",
                       raw[m.end():], flags=re.IGNORECASE)
    marker_tag = "DIV" if tag in ("div", "p") else "SPAN"
    css = fold_cell_styles(attrs)
    # TAG-IMPLIED stylers carry no style attribute — the tag name IS the
    # styling, so the CSS is derived here, from the tag, exactly like an attr
    # style would be: `<bdo dir=X>` ≡ bidi-override; `<small>`/`<big>` ≡ the
    # UA-stylesheet `font-size:smaller/larger` (a relative step, not a pinned
    # percentage).
    if tag == "bdo":
        dm = re.search(r"\bdir\s*=\s*\"?\s*(ltr|rtl)", attrs, re.IGNORECASE)
        css = (["unicode-bidi:bidi-override"]
               + ([f"direction:{dm.group(1).lower()}"] if dm else [])
               + css)
    elif tag in ("small", "big"):
        css = [f"font-size:{'smaller' if tag == 'small' else 'larger'}"] + css
    return marker_tag, ";".join(css), inner_raw


def _process_style_open(raw):
    """STYLE_OPEN — an UNPAIRED `<div|span|ins attrs>` open: emit its style marker
    ALONE («DIV[style:CSS]» / «SPAN[style:CSS]»), no close.

    The twin of «P»: an open-only marker whose close is the BROWSER's job.  Reached
    only when no balanced matcher could bound the tag — because the source's spans
    OVERLAP (a `<div>` opened inside `{{EB1911 fine print/s}}…{{/e}}` and closed
    after it), so the close is a real tag living in a different span and rides out
    as its own STYLE_CLOSE mark.  Same peel as the balanced HTML_STYLE producer, so
    one wrapper spells its CSS one way whether or not it happened to nest.

    Unlike `style_block` there is no «CTR» shortcut and no empty-content bail: a
    lone opener HAS no content to inspect, and dropping it would drop the styling
    of everything that follows it."""
    peel = _html_style_peel(raw)
    if peel is None:                          # not a styler open — carry raw
        return raw
    marker_tag, css, _ = peel
    return f"«{marker_tag}[style:{css}]»"


def _process_style_close(raw):
    """STYLE_CLOSE — an UNPAIRED `</div>`/`</span>`/`</ins>`: emit «/DIV» / «/SPAN».

    The close half of an overlapping span (its open is outside this one), or the
    close of a bare wrapper.  Tag→marker is the SAME mapping `_html_style_peel`
    uses on the open side (span/ins → SPAN, div → DIV), so the two halves of one
    source tag always agree on which marker they are."""
    m = re.match(r"</\s*([A-Za-z]+)", raw)
    tag = m.group(1).lower() if m else "div"
    return "«/DIV»" if tag in ("div", "p") else "«/SPAN»"


def _wrap_html_style(raw, body, ctx):
    """HTML_STYLE wrap (a `_PR_WRAP` row): a `<div>`/`<p>`/`<span>`/`<ins>` carrying style
    (`{{Ts}}` / `style=` / `align=`).  Style ⊥ structure — the HTML twin of STRIP.  The classified
    inner (a nested table / MATH / verse / footnote → a NODE) arrives substituted as `body`; the
    style shell (tag + CSS) is re-derived from raw via the shared `_html_style_peel`, then wrapped
    by `style_block` — «CTR» for a pure-centred block, «DIV[style:CSS]» / «SPAN[style:CSS]»
    otherwise.  Subsumes body-text's `_p_ts` / `_div_ts` / `_span_ts` and the styled-`<div>`→
    figure gate."""
    from wikikit.pipeline.stages.elements._tables import style_block
    peel = _html_style_peel(raw)
    if peel is None:                          # opener didn't match — pass raw through
        return raw
    marker_tag, css, _ = peel
    return style_block(body.strip(), css=css, tag=marker_tag)


def _wrap_param_default(raw, body, ctx):
    """PARAM_DEFAULT — an unbound `{{{name|default}}}` parameter reference renders
    its DEFAULT (MediaWiki's rule in article space; the recursed default arrives as
    ``body``).  A bare `{{{name}}}` renders literally in MediaWiki too, so it is
    carried raw — a faithful leak, never a crash."""
    if re.match(r"\{\{\{[^{}|]+\|", raw):
        return body
    return raw


_NAMED_PARAM_RE = re.compile(r"^\s*([A-Za-z][\w -]*?)\s*=\s*([^|]*)\|")


# The same params written at the END of the content instead of the start; only
# the three MAPPABLE keys, so ordinary prose ending in `|word=value` is left
# alone (see the tail loop in `_carry_named_params`).
# The value may not contain BRACES.  Anchored at `$`, a `[^|]*?` value ran
# straight through the closing `}}` of a NESTED template: INDIGO's
# `{{nowrap|…{{dual line|A|B|style=…;}}}}` had its inner `dual line` close
# eaten and its style hoisted onto the nowrap, leaving `{{dual line|A|B`
# unterminated and visible.  A CSS value never carries a brace, so excluding
# them keeps the param at the top level of the content where it belongs.
_TRAILING_PARAM_RE = re.compile(
    r"\|\s*(small|style|width)\s*=\s*([^|{}]*?)\s*$", re.IGNORECASE)


def _param_css(key, val):
    """A styler NAMED param -> the CSS declaration(s) it carries, or [].

    ONE map, because the same params are written at the head of a styler's
    content and at its tail, and two copies of a three-branch mapping is how the
    head and tail come to disagree ([[feedback_tune_dont_fork]]).  An unmapped
    key returns [] and the CALLER decides what that means -- dropped at the head
    (it is unambiguously a param slot), left as content at the tail (it may be
    prose).
    """
    key, val = key.strip().lower(), val.strip()
    if key == "small" and val.lower() in ("yes", "y", "1", "true"):
        return ["font-size:83%"]
    if key == "style" and val:
        return [val.rstrip(";")]
    if key == "width" and val:
        return ["width:" + val]
    return []


def _carry_named_params(inner_raw):
    """Pull leading `name=value|` NAMED params off a styler's content and map them
    to CSS — CARRY them (they're presentation: `{{Hebrew|small=yes|א}}` renders the
    glyph smaller), don't drop.  `small`→`font-size:83%` (the corpus 'smaller'
    value), `style`→verbatim, `width`→`width:VALUE`.  A genuinely-unmappable param
    (rare 1-off) is dropped — there is no CSS to carry it as.  The trailing `|` is
    required, so a single `=`-bearing content segment (`{{nowrap|a=b}}`) stays
    content.  Returns (content_after_params, [css, …])."""
    css: list[str] = []
    while True:
        m = _NAMED_PARAM_RE.match(inner_raw)
        if m is None:
            break
        # An unmappable 1-off param yields nothing and is dropped — a leading
        # `name=value|` is unambiguously a param slot, so there is no content to
        # lose.
        css += _param_css(m.group(1), m.group(2))
        inner_raw = inner_raw[m.end():]
    # A styler may also put its named param LAST — `{{fine block|Fig. 8.—A ventral
    # view…|style=line-height:112%}}` — and only the leading form was pulled, so
    # the trailing one rode into the prose as visible `|style=line-height:112%`
    # (METAMORPHOSIS, ROBES).  Same params, same CSS, same carry; only the
    # position differs, so it is the same function and not a second one
    # ([[feedback_tune_dont_fork]]).
    #
    # STRICTER at the tail than at the head on purpose: only a MAPPABLE key is
    # taken.  The leading loop may drop an unmappable param because a leading
    # `name=value|` is unambiguously a param slot, but content genuinely ending
    # in `|word=value` is ordinary text, and dropping that would be content loss
    # rather than presentation carry.
    while True:
        m = _TRAILING_PARAM_RE.search(inner_raw)
        if m is None:
            break
        css += _param_css(m.group(1), m.group(2))
        inner_raw = inner_raw[:m.start()]
    return inner_raw, css


def _lang_peel(raw):
    """Peel a script wrapper `{{hebrew|small=y|גָּלִיל}}` → (glyph content, param CSS).

    The glyphs ARE the content, but the wrapper may carry leading NAMED params —
    `small=y|` renders the glyph smaller (375 uses corpus-wide: hebrew/he ×
    y/yes/1).  Taking everything after the FIRST pipe leaked those params into the
    prose as literal text (`small=y|גָּלִיל` in GALILEE).  They are presentation,
    so they are CARRIED as CSS by the SAME `_carry_named_params` the styler peel
    uses ([[feedback_tune_dont_fork]]) — never dropped, never leaked."""
    body = raw.strip()
    if body.startswith("{{"):
        body = body[2:]
    if body.endswith("}}"):
        body = body[:-2]
    return _carry_named_params(body.partition("|")[2])


def _strip_peel(raw):
    """Peel a PIPE-form styler `{{name|content}}` → (name, clean content, param CSS).
    Drop the matched `{{name|` opener + trailing `}}`, the `1=` explicit-positional
    escape (guards a literal `=`; a real named param never has a bare-number key), and
    leading NAMED params (`{{Hebrew|small=yes|א}}` — presentation, CARRIED as CSS, not
    dropped), then convert the wrapper's own top-level `<br>` to «BR».  Shared so the
    STRIP producer (name + param_css for the style shell) and `_classify_strip_composite`
    (the clean content to recurse into child nodes) peel one and the same way."""
    from wikikit.pipeline.stages.elements._tables import _TEMPLATE_STYLE_RE
    tm = _TEMPLATE_STYLE_RE.match(raw)
    inner_raw = re.sub(r"^\s*\d+\s*=\s*", "",
                       re.sub(r"\}\}\s*$", "", raw[tm.end():]))
    inner_raw, param_css = _carry_named_params(inner_raw)
    return tm.group(1).lower(), inner_raw, param_css


def _see_name_in_small_caps(body, spec, ctx):
    """A cross-reference's name, printed in small capitals after a see/cf./
    compare cue ("see {{sc|Hydromechanics}}"): stamped as the see window would
    stamp it, INSIDE the small capitals — the shape the source's own linked
    ones take ({{sc|{{1911link|X}}}}).  The cue is the left neighbour's
    (`ctx.prev_marker`); a centred small-caps heading, or content already
    holding a marker (a link the source made), is left as it is.  Same kind,
    same untrusted resolve policy as every see stamp."""
    if ctx is None:
        return body
    if _book_cites_its_own_way():
        return body
    name = body.strip()
    if (not spec.get("sc") or spec.get("ctr") or not name[:1].isalpha()
            or "«" in name or "\x01" in name or len(name) > 80):
        return body
    m = _SEE_CUE_BEFORE_RE.search(ctx.prev_marker or "")
    if m is not None:
        kind = "see_also" if "also" in m.group("cue").lower() else "see"
    else:
        # a later name of an enumeration: the left neighbour only a separator,
        # the sibling before it a name this stamped ("see A, B and C")
        before = _SEE_NAME_STAMPED_RE.search(ctx.prev2_marker or "")
        if before is None or not _SEE_ENUM_SEP_RE.fullmatch(ctx.prev_marker or ""):
            return body
        kind = before.group("kind")
    return f"«LN[{kind}]:{name}|{name}«/LN»"


def _wrap_strip(raw, body, ctx):
    """STRIP wrap (a `_PR_WRAP` row): the template-form styler `{{center|…}}` / `{{block center|…}}`
    / `{{Fine block|…}}` / `{{csc|…}}` / ….  Style ⊥ content.  The peel already gave `body` the
    right content — the PIPE form's recursed inner, or the BARE form's spec-default constant — so
    here we re-derive name + carried-param CSS from raw and wrap via `style_block`."""
    from wikikit.pipeline.stages.elements._tables import (
        _TEMPLATE_STYLE_RE, _TEMPLATE_STYLE_WRAPPERS, style_block)
    if _TEMPLATE_STYLE_RE.match(raw):        # pipe form — carried named-param CSS
        name, _, param_css = _strip_peel(raw)
    else:                                    # bare form — spec default, no carried params
        name = re.match(r"\{\{\s*([^|{}]+?)\s*\}\}", raw).group(1).strip().lower()
        param_css = []
    spec = _TEMPLATE_STYLE_WRAPPERS[name]
    body = _see_name_in_small_caps(body, spec, ctx)
    css = ";".join(c for c in [spec.get("css", ""), *param_css] if c)
    # A carried param on a tag-less script wrapper ({{Hebrew}} = {}) decorates an
    # inline glyph → SPAN, not the block DIV default.
    tag = spec.get("tag") or ("SPAN" if param_css else "DIV")
    return style_block(body.strip(), css=css, tag=tag,
                       ctr=spec.get("ctr", False), sc=spec.get("sc", False))


def _process_title(raw, inner, context, inner_registry):
    """TITLE producer (the «TITLE»…«/TITLE» stamp from preprocess_article).

    TITLE is special: it feeds BOTH the DISPLAY heading marker («TITLE:…«/TITLE»)
    and — via that same marker, stripped to text — the PLAIN title field.  The raw
    span carries a trailing JOINT (a comma, or a terminator period) that in print
    joins the headword to the body; `strip_title_joint` removes it (in
    `_classify_title_composite`, before the recurse) so neither output dangles it.

    `_classify_title_composite` decomposed the joint-stripped heading into child
    nodes; we substitute their markers into `inner` — no produce-time re-
    `process_elements`, so a `«FN` in a bracketed title is a REF NODE in the one
    tree (which lets `resolve_ref_bodies` see the title's footnote definition),
    not a re-parse with fresh placeholders that don't match the resolved body."""
    content = inner
    if inner_registry is not None:
        content = substitute_children(content, inner_registry)
    return f"«TITLE:{content}«/TITLE»"


# `{{size|KEYWORD|X}}` (FRAME-dissolution home for `size`) — the keyword font-size
# scale mapped to CSS font-size keywords; PARAM carries it like any arg-1 styler.
_SIZE_KEYWORD_CSS = {"xxl": "xx-large", "xl": "x-large", "l": "large",
                     "m": "medium", "s": "small", "xs": "x-small", "xxs": "xx-small"}


def _param_peel(raw):
    """Peel a param-valued styler `{{name|value|content}}` → (name, value, clean content).
    The CSS value rides in arg-1, the content is arg-2+ (its own pipes kept); the content's
    top-level `<br>` is carried as «BR».  Shared so `process_param` (name + value → CSS) and
    `_classify_param_composite` (the content to recurse into child nodes) peel one and the same
    way — the PARAM twin of `_strip_peel`."""
    from wikikit.pipeline.stages.elements._tables import _TEMPLATE_PARAM_STYLE_RE
    pm = _TEMPLATE_PARAM_STYLE_RE.match(raw)
    name = re.sub(r"\s+", " ", pm.group(1).strip().lower())
    rest = re.sub(r"\}\}\s*$", "", raw[pm.end():])
    bar = rest.find("|")
    value = (rest[:bar] if bar >= 0 else "").strip()
    return name, value, rest[bar + 1:] if bar >= 0 else rest


def _recurse_slot_content(raw, label):
    """The ONE recursive slot — EXACTLY as the old producer passed it to `process_elements` — for
    a single-slot leaf producer, per label; `_classify_recurse_slot` decomposes it into nodes.
    Returns the slot.  Mirrors each producer's slot parse so the classified slot matches what the
    producer wraps."""
    if label == "LANG":                       # script wrapper → its bare content (glyphs)
        return _lang_peel(raw)[0]
    if label == "CONTENT_EXTRACT":            # tooltip/abbr/lang/sic/… → its one DISPLAY arg
        return _content_parse(raw)[1]
    if label == "ANCHOR":                     # `{{anchor+|id|display}}` → the display (else "")
        return _anchor_display(raw)
    if label == "SUBSUP":                     # `{{sub|x}}`/`{{sup|x}}` → x (translated by the wrap)
        m = re.match(r"\{\{\s*(?:sub|sups?)\s*\|(.*)\}\}\s*$", raw, re.IGNORECASE | re.DOTALL)
        return m.group(1) if m else ""
    if label == "SPAN_TITLE":                 # `<span title=T>X</span>` → X (the wrap adds title)
        return _span_title_slot(raw)
    if label in _LINK_LABELS:                 # a link → its DISPLAY slot (both [[…]] and {{…}} forms)
        return _link_display(raw, label)
    if label == "PARAM":                      # {{Fs|value|X}} param-styler → its content (arg-2+)
        return _param_peel(raw)[2]
    if label == "HTML_STYLE":                 # <div|span … style>X</> → the clean inner (<br>→«BR»)
        p = _html_style_peel(raw)
        return p[2] if p else ""
    if label == "STRIP":                      # {{name|X}} styler → content; bare {{name}} → spec default
        from wikikit.pipeline.stages.elements._tables import (
            _TEMPLATE_STYLE_RE, _TEMPLATE_STYLE_WRAPPERS)
        if _TEMPLATE_STYLE_RE.match(raw):
            return _strip_peel(raw)[1]
        bare = re.match(r"\{\{\s*([^|{}]+?)\s*\}\}", raw)
        if bare is None:
            # Neither `{{name|X}}` nor bare `{{name}}`: a malformed styler in the
            # SOURCE (the DNB's `{{sc}Will. Malm.}}`, a `}` typed for `|`).  Name it,
            # so the fix — a correction — is findable; it used to die as a bare
            # AttributeError on `None.group`.
            raise ValueError(f"malformed styler template in the source: {raw[:80]!r}")
        return _TEMPLATE_STYLE_WRAPPERS[bare.group(1).strip().lower()].get("bare", "")
    args = re.sub(r"\}\}\s*$", "", re.sub(r"^\{\{", "", raw))
    if label == "LB":                         # `{{lb-|N}}` → the quantity N
        return re.sub(r"^\s*lb-?\s*\|?\s*", "", args,
                      flags=re.IGNORECASE).strip()
    if label == "CITE":                       # `{{cite|Title}}` → the title
        return args.partition("|")[2].strip()
    if label == "MAIN_OTHER":                 # `{{main other|main|other}}` → the main copy (param 1)
        from wikikit.pipeline.stages.elements._frame import _main_other_content
        return _main_other_content(raw)
    if label == "SPLIT_WORD":                 # page-split word → the rejoined word (END → empty)
        from wikikit.pipeline.stages.elements._splitword import (
            _split_word_word, _marker_name, _END_NAMES)
        if _marker_name(raw) in _END_NAMES:
            return ""
        return _split_word_word(raw)
    if label == "PARAM_DEFAULT":              # {{{name|default}}} → the default ("" if bare)
        m = re.match(r"\{\{\{[^{}|]+\|(.*)\}\}\}\s*$", raw, re.DOTALL)
        return m.group(1) if m else ""
    return ""


# ── Strategy: peel → recurse → wrap ──────────────────────────────────────────
# ONE mechanism for every producer that peels an outer, recurses its inner slot(s) to child
# nodes, and wraps the result.  The per-label variation is DATA, not code: the classifier peels
# the slot (`_recurse_slot_content`, the PEEL side) and `_PR_WRAP[label]` turns the substituted
# body into the label's marker.  Adding such a producer is a ROW in `_PR_WRAP`, not a bespoke
# function — the same collapse the figure/image family already got (see the `_process_image`
# note further down).  `body` arrives substituted-but-unstripped; each wrap owns its own strip.
def _wrap_italic(raw, body, ctx):
    b = body.strip()
    return f"«I»{b}«/I»" if b else ""


def _wrap_lb(raw, body, ctx):
    b = body.strip()
    return f"{b} lb" if b else "lb"


def _wrap_bare(raw, body, ctx):
    return body.strip()


def _wrap_lang(raw, body, ctx):
    """LANG wrap: the glyphs are the text, so the wrapper contributes nothing —
    UNLESS it carried a presentation param (`{{hebrew|small=y|…}}`), which rides
    out as an inline «SPAN[style:…]» exactly as the styler family does."""
    from wikikit.pipeline.stages.elements._tables import style_block
    css = ";".join(_lang_peel(raw)[1])
    body = body.strip()
    return style_block(body, css=css, tag="SPAN") if css else body


def _wrap_param(raw, body, ctx):
    """PARAM wrap (a `_PR_WRAP` row): the param-valued styler `{{Fs|108%|X}}` / `{{font size|N%|X}}`
    (+ ti / margin-left / size).  Same styler family as STRIP, but the CSS value is arg-1; re-
    derived from raw via `_param_peel` (a bare integer arg is a percent; a `size` keyword → a CSS
    font-size keyword).  Wraps the substituted body as an INLINE «SPAN[style:…]»."""
    from wikikit.pipeline.stages.elements._tables import (
        _TEMPLATE_PARAM_STYLE_WRAPPERS, style_block)
    name, value, _content = _param_peel(raw)
    tmpl, pct = _TEMPLATE_PARAM_STYLE_WRAPPERS[name]
    if name == "size":           # keyword size (xl/l/…) → a CSS font-size keyword
        value = _SIZE_KEYWORD_CSS.get(value.lower(), value)
    if pct and value.isdigit():
        value += "%"             # font-size family: bare int is a percent
    elif not value and "letter-spacing" in tmpl:
        value = "0.1em"          # {{lsp||X}}: arg-1 empty → default spacing
    return style_block(body.strip(), css=tmpl.format(v=value) if value else "",
                       tag="SPAN")


# label → how to WRAP the substituted body into its marker.  Grows as each peel/recurse/wrap
# producer folds in (its bespoke producer function deleted, replaced by this one row).  NB: every
# wrap named here must be DEFINED ABOVE this dict (module-load order).
_PR_WRAP = {
    "CITE":       _wrap_italic,   # {{cite|Title}}          → «I»Title«/I»
    "LB":         _wrap_lb,       # {{lb-|N}}               → "N lb" / "lb"
    "LANG":       _wrap_lang,     # {{greek|X}}             → X  (+ carried small=)
    "SPLIT_WORD": _wrap_bare,     # {{hws|frag|WORD}}       → WORD (END → "")
    "MAIN_OTHER": _wrap_bare,     # {{main other|main|other}} → main copy (param 1)
    "PARAM_DEFAULT": _wrap_param_default,  # {{{width|100%}}} → 100% ; bare {{{x}}} → literal
    "BLOCKQUOTE": _wrap_bare,     # <blockquote><poem>…</> → recursed inner (verse self-indents)
    # the «LN:target|display» family — one wrap each, all on the shared `_link_display` peel
    "EB1911_ARTICLE_LINK": _wrap_article_link,
    "TARGET_FIRST_LINK":   _wrap_target_first,
    "CROSS_WORK_LINK":     _wrap_cross_work,   # {{DNB lkpl}} → its printed display, unlinked
    "EB1911_SELFREF":      _wrap_selfref,
    "AUTHOR_LINK":         _wrap_author_link,
    "FRAGMENT_LINK":       _wrap_fragment_link,
    "WIKILINK":            _wrap_wikilink,
    # stylers — the substituted body wrapped by `style_block`; each re-derives its CSS from raw
    "PARAM":      _wrap_param,        # {{Fs|108%|X}}      → «SPAN[style:…]»X
    "HTML_STYLE": _wrap_html_style,   # <div|span … style>X → «DIV/SPAN[style:…]»X / «CTR»
    "STRIP":      _wrap_strip,        # {{center|X}}/{{csc|X}}/… → style_block (pipe or bare form)
    "CONTENT_EXTRACT": _wrap_content_extract,  # {{tooltip|X|hint}}→«SPAN[title]»X; lang/sic/…→X
    "ANCHOR":     _wrap_anchor,       # {{anchor+|id|X}} → «ANCHOR:id»X ; {{anchor|a|b}} → anchors
    "SUBSUP":     _wrap_subsup,       # {{sub|x}}/{{sup|x}}   → Unicode sub/superscript
    "SPAN_TITLE": _wrap_span_title,   # <span title=T>X</span> → «SPAN[title:T]»X (furniture→X)
}


def _make_peel_recurse(label):
    """Bind one `_PR_WRAP` row into a dispatch handler: substitute the classified children, then
    wrap.  The wrap gets (raw, body, ctx) — most ignore ctx; the rare one needs it (the ref
    producer reads `ctx.ref_bodies`).  `produce_tree` post-substitutes too, so this is the whole
    producer."""
    wrap = _PR_WRAP[label]
    return lambda raw, inner, ctx, reg: wrap(raw, substitute_children(inner, reg), ctx)


def _process_fraction(raw, inner, context, inner_registry):
    """FRACTION producer: a `{{sfrac|n|d}}`-family fraction reassembled from its decomposed
    CELL markers.  `_classify_fraction_composite` chopped the slots (`_fraction_parse`) and
    recursed each — so a `{{Greek}}`/`{{sub}}`/`<math>` in a numerator is a real child node;
    here we read the cell markers and PRODUCE the fraction (vulgar-Unicode where available,
    else `n/d`).  The reassembly FORM re-derives from raw — the producer's own leaf parse,
    like IMAGE re-reading file/width/align while its caption is the decomposed child.
    Replaces body-text's `_expand_fractions` flatten."""
    from wikikit.pipeline.stages.elements._fraction import (
        _fraction_parse, _frac, _strip_latex_font)
    form, _slots = _fraction_parse(raw)
    cells = _cell_markers(inner_registry)
    if form == "over":
        # Bar-less LaTeX-ish `num \over den` (`{{1\over 2}}` / `{{\it a \over b}}`) — a leading
        # `\it`/`\rm` font directive has no Unicode form here, dropped.  (Reaches the producer
        # only via the bare standalone form; in real bodies every `\over` rides inside an opaque
        # `<math>`, so this is the harness-exercised / defensive path.)
        num = _strip_latex_font(cells[0].strip()) if cells else ""
        den = _strip_latex_font(cells[1].strip()) if len(cells) > 1 else ""
        return _frac(num, den)
    if form == "bare":                          # a bare `{{sfrac}}` — echo the name (defensive)
        return re.sub(r"\}\}\s*$", "", re.sub(r"^\{\{", "", raw))
    # piped / binom — positional count selects mixed / num-den / 1-n
    if len(cells) >= 3:
        rendered = f"{cells[0].strip()}{_frac(cells[1], cells[2])}"
    elif len(cells) == 2:
        rendered = _frac(cells[0], cells[1])
    elif len(cells) == 1:
        rendered = _frac("1", cells[0])
    else:
        rendered = ""
    # Binomial coefficient — a GROUPED pair (parens), not a bare bar-fraction.
    return f"({rendered})" if form == "binom" else rendered


# ── Producer dispatch ─────────────────────────────────────────────────
#
# Flat label → producer table.  Both wikitable sub-kinds (returned by
# `classify` for `element_type=TABLE`) and single-label element types
# (returned trivially) coexist in one dict.  Replaces the previous
# two-level dispatch (`_ELEMENT_HANDLERS` → `_dispatch_table` →
# `_TABLE_KIND_HANDLERS`).
_PRODUCER_DISPATCH: dict[str, _ElementHandler] = {
    # Paired-wrapper span (walker SHAPE_PAIRED_WRAPPER, classifier routes the
    # `{{NAME/s}}…{{NAME/e}}` centring family → CENTER) → «CTR».
    "CENTER": _process_center,
    # The four structures drained out of the former STYLED shape, each its own
    # single-structure producer (verbatim former `_process_styled` branch).
    # SPAN_TITLE — `<span title="T">X</span>` translit-tooltip / editorial-drop:
    # generated from `_PR_WRAP` below (peel/recurse/wrap).
    # SHOULDER — `{{EB1911 Shoulder Heading|…}}` marginal section label → «SH».
    "SHOULDER": process_shoulder,
    # RUNNING_HEADER — `{{rh|l|c|r}}` 3-column flex frame.
    "RUNNING_HEADER": process_running_header,
    # STRIP / HTML_STYLE / PARAM — the styler family, generated from `_PR_WRAP` (peel/recurse/wrap
    # → `_wrap_strip` / `_wrap_html_style` / `_wrap_param`, all wrapping the substituted body with
    # `style_block`).  STRIP's peel branches pipe-form content vs the bare form's spec default.
    # (Figure `{|`-tables are de-recognized: LEGENDED_FIGURE / CAPTIONED_FIGURE(
    # _INLINE) / LEGENDED_FIGURE_BESIDE/_CHILD / FIGURE_GROUP / UNPAIRED_FIGURE_GROUP
    # / LAYOUT_WRAPPER / FIGURE classify as TABLE and dispatch to the same
    # `_process_table_unified` below.  A plate is an article fragment, processed
    # identically — the shadow producer they fed is gone.)
    # INLINE_GLYPHS — a `{|…|}` with no `|-` rows that flows `<hiero>` glyphs
    # (and the odd glyph-image) inline in a sentence; the transcriber's table
    # is layout scaffolding, not data.  A decompose node of CELL children (like
    # RUNNING_HEADER); the producer concatenates them into one inline run.
    "INLINE_GLYPHS": _process_inline_glyph_wrapper,
    # TABLE — every wikitable (`{|`) and HTML `<table>`, whatever its
    # source sub-shape (data grid, single-column text box, verse-quotation,
    # compound/nested, rowspan-complex), decomposes through the ONE
    # recursive table engine.  The classifier's table predicates gate only
    # table-vs-(math/chem/figure/glyph); among themselves they make no
    # distinction the producer cares about, so there is one label and one
    # dispatch entry.
    "TABLE": lambda raw, inner, ctx, reg:
        _process_table_unified(raw, inner, reg, ctx),
    # The table composite's own nodes (built by `_classify_table_composite`): a
    # ROW wraps its ordered cell placeholders in `<tr>`, a TD/TH wraps its
    # (classified) cell content in `<td>`/`<th>`, a CAPTION passes its recursed
    # content through for the TABLE producer to wrap in `<caption>`.  Each folds
    # its raw attr-slot at the wrap via the shared `_tag` — the ONLY table-
    # specific production; everything inside a cell rode `classify_article`.
    "ROW": lambda raw, inner, ctx, reg: _tag("tr", raw, inner),
    "TD": lambda raw, inner, ctx, reg: _process_cell("td", raw, inner, reg),
    "TH": lambda raw, inner, ctx, reg: _process_cell("th", raw, inner, reg),
    "CAPTION": _passthrough_inner,
    # CELL — a decompose cell node (RUNNING_HEADER, and the multi-slot set as it folds in):
    # passthrough, its marker IS its recursed content; the container producer reassembles.
    "CELL": _passthrough_inner,
    # Single-label kinds — element_type == label.
    # CHART2 — a genealogy block → its pre-cropped image + any inner-<ref> footnotes (classified
    # as REF children by `_classify_chart2_composite`; the producer substitutes their «FN»).
    "CHART2": _process_genealogy,
    "MATH": lambda raw, inner, ctx, reg: _process_math(raw, inner),
    "SCORE": lambda raw, inner, ctx, reg: _process_score(inner),
    # BR — an explicit `<br>` line break, walker-owned.  A leaf constant: emit the
    # canonical break marker «BR» (the same one `{{br}}` yields via SPACER).
    "BR": lambda raw, inner, ctx, reg: "«BR»",
    # STYLE_OPEN / STYLE_CLOSE — the two halves of an UNPAIRED `<div>`/`<span>`/
    # `<ins>`.  Leaf marks, not containers: each emits its own marker and the
    # browser pairs them, which is the only way to carry a styling span that
    # OVERLAPS another (the source's `<div>`-across-fine-print) rather than nesting.
    "STYLE_OPEN": lambda raw, inner, ctx, reg: _process_style_open(raw),
    "STYLE_CLOSE": lambda raw, inner, ctx, reg: _process_style_close(raw),
    # WRAP_OPEN / WRAP_CLOSE — the template-form twins: one half of an unpaired
    # `{{NAME/s}}`…`{{NAME/e}}` styler.  Same "a styler is a mark" answer as
    # STYLE_OPEN/STYLE_CLOSE, one syntax up.
    "WRAP_OPEN": lambda raw, inner, ctx, reg: _process_wrap_half(raw, True),
    "WRAP_CLOSE": lambda raw, inner, ctx, reg: _process_wrap_half(raw, False),
    "REF_SELF": lambda raw, inner, ctx, reg:
        _process_ref_self(raw, ctx.ref_bodies),
    "REF": lambda raw, inner, ctx, reg:
        _process_ref(raw, inner, ctx.ref_bodies),
    # IMAGE — every image spelling (bare `[[File:]]`, `{{Css image crop}}`,
    # `{{raw image}}`, `thumb`/`frame`, `{{plain image with caption}}`,
    # `{{img float|figure|FI}}`).  The classifier labels them all IMAGE; the ONE
    # producer parses the spelling to a filename and, if the wrapper glued a caption
    # on, renders it CENTERED DIRECTLY BELOW the plate (a centered `«DIV»` block).  An
    # image is a pure leaf; a free-standing sibling caption still recurses in place.
    "IMAGE": _process_image,
    # DUAL_LINE — `{{dual line|A|B}}`, a pure layout primitive (two-line
    # stack: table headers, hyphenations, figure-caption splits, stacked
    # math/chem notation).  A decompose node of two CELL children, so its
    # chem/math content is produced by its own producer — no chem/math-
    # specific dual_line label or producer (see the classifier note: the
    # old CHEM_DUAL / MATH_DUAL split was speculative specificity).
    "DUAL_LINE": _process_dual_line,
    # FRACTION — the `{{sfrac|n|d}}` family, a decompose node of CELL slots the
    # producer reassembles to a vulgar glyph or `n/d`.
    "FRACTION": _process_fraction,
    # LB — `{{lb-|N}}` pound-weight glyph leaf (out of body-text's flat re.sub).
    # LB — generated from `_PR_WRAP` below (peel/recurse/wrap).
    # NOWIKI — `<nowiki>X</nowiki>` wiki-escape; unwrap to the literal inner.
    "NOWIKI": lambda raw, inner, ctx, reg: _process_nowiki(raw),
    # INCLUDEONLY — `<includeonly>X</includeonly>` transclusion complement of
    # noinclude: its inner IS the transcluded content → unwrap, keep the recursed
    # inner (non-opaque, so `inner` is already walked).
    "INCLUDEONLY": lambda raw, inner, ctx, reg: inner,
    # COORDINATES — `{{EB1911 Coordinates|D|M[|S]|H}}` geographic coordinate → D°M′[S″]H.
    "COORDINATES": lambda raw, inner, ctx, reg: _process_coordinates(inner),
    # CITE — `{{cite|Work Title}}` → «I»title«/I»; the framework already recursed any
    # embedded `[[link]]` in the (placeholdered) inner.
    # CITE — generated from `_PR_WRAP` below (peel/recurse/wrap).
    # SUBSUP — `{{sub|x}}`/`{{sup|x}}` typography: generated from `_PR_WRAP` (peel/recurse/wrap).
    # MATH_EQUATION — one label for the labeled-display-equation templates
    # (equation / MathForm1 / ne): a decompose node of a NUMBER cell + a BODY
    # cell the producer reassembles into the `«EQN:…»` block.  (`<math>` tags
    # inside stay opaque leaves — that's the math-qua-math bit.)
    "MATH_EQUATION": _process_math_equation,
    # CONTRIBUTOR_FOOTER — the `{{EB1911 footer …}}` signature.  Renders ONLY the initials
    # signoff a reader sees (right-aligned parenthetical); the byline binding is harvested
    # separately by extract_contributors off those initials, via the vol-29/front-matter index.
    "CONTRIBUTOR_FOOTER": lambda raw, inner, ctx, reg:
        _process_contributor_footer(raw),
    # The «LN:target|display» link family (EB1911_ARTICLE_LINK / TARGET_FIRST_LINK / AUTHOR_LINK /
    # EB1911_SELFREF / FRAGMENT_LINK / WIKILINK) is generated from `_PR_WRAP`
    # below (peel/recurse/wrap): `_link_display` peels the display, each `_wrap_*` parses the
    # target from raw and emits «LN».
    # Spacer leaves — em/gap/clear/anchor/ditto/dhr/rule → atomic char/marker.  `ctx` rides in
    # for the ONE context-dependent leaf: a `{{dhr}}` divider is block («DHR») in prose, inline
    # («DHRI») inside a TABLE/REF — the same sticky-flag distinction verse/outline carry.
    "SPACER": lambda raw, inner, ctx, reg: process_spacer(raw, ctx),
    # HANGING_INDENT — `{{hi|W|text}}` / `{{hanging indent|W|text}}` / `{{outdent|text}}`:
    # render the block at the source's own indent width (default 2em), recurse the text.
    "HANGING_INDENT": process_hanging_indent,
    # INDENT — a `:`-marked paragraph: render the indent the source states (1.6em per
    # colon), recurse the text.  Its sibling above by shape and by carry; what the
    # source marks is an indent, so an indent is what we emit — no inferred ladder.
    "INDENT": process_indent,
    # INDENT_BLOCK — `{{left margin/s|W}}…{{left margin/e}}`: the same
    # sentence one syntax up, a whole block indented by a stated width.
    "INDENT_BLOCK": process_indent_block,
    # BRACE — `{{brace2|N|dir}}`: render a row-spanning curly brace glyph, not the
    # leaked `N|dir` arguments (and not nothing).
    "BRACE": lambda raw, inner, ctx, reg: process_brace(raw),
    # LANG — `{{greek|…}}` / `{{polytonic|…}}` / …: unwrap to content (glyphs are text).
    # LANG — generated from `_PR_WRAP` (peel/recurse/wrap).
    # ({{11co}} now routes to COORDINATES too — one coordinate producer, no per-format fork.)
    # DOUBLE_BRACE_LEAK — a template we don't handle yet: emit it RAW so it leaks
    # visibly (surfaces in the audit), never crashing the walk.
    "DOUBLE_BRACE_LEAK": lambda raw, inner, ctx, reg: raw,
    # REFS — a footnote-list emitter (smallrefs / reflist / ref / blockref) → empty
    # (footnotes render inline in this edition).
    "REFS": lambda raw, inner, ctx, reg: process_refs(raw, ctx),
    # TOC_ROW — one `{{Dotted TOC line}}` / `{{Dotted TOC page listing}}` /
    # `{{TOC line}}` dotted-leader row: a decompose node of a left-label CELL and a
    # right-value CELL, rendered in place inside whatever fences it ({|, <div>, block-center).
    "TOC_ROW": process_toc_row,
    # SPLIT_WORD — `{{hws}}`/`{{hwe}}`/`{{lps}}`/`{{lpe}}`: a page-split word; the
    # start marker rejoins it, the end marker renders empty.
    # SPLIT_WORD — generated from `_PR_WRAP` (peel/recurse/wrap).
    # MAIN_OTHER — `{{main other|main|other}}`: keep param 1 (main-namespace copy).
    # MAIN_OTHER — generated from `_PR_WRAP` (peel/recurse/wrap).
    # MISSING — a missing-asset placeholder → a visible `[missing …]` stub.
    "MISSING": lambda raw, inner, ctx, reg: process_missing(raw, ctx),
    # Content extractors — tooltip/abbr carry the hint as «SPAN[title:…]»;
    # lang/sic/dropinitial/fqm unwrap to the display arg.
    # POEM / HIEROGLYPH — generated from `_MARKER_WRAP` below (wrap the recursed inner in a marker).
    "PPOEM": _process_ppoem,
    # LIST / LIST_ITEM — what the source marks as a list, carried as one: the
    # nesting is the source's (a sublist sits inside its parent «LI») and the
    # numbering is the source's (`type` on the open tag, the browser numbering
    # the items).  No depth ladder and no minted "I. "/"A. " labels: that was the
    # OUTLINE taxonomy this replaces ([[project_outline_arc]]).
    "LIST": process_list,
    "LIST_ITEM": process_list_item,
    # TITLE — the «TITLE»…«/TITLE» stamp from preprocess_article.  A COMPOSITE:
    # `_classify_title_composite` decomposed the joint-stripped heading into child nodes;
    # the producer substitutes their markers (no produce-time re-walk).  The viewer renders
    # the node in-stream as the H1; `walk_article` decodes it to the plain `title` field.
    "TITLE": _process_title,
    # SECTION — `<section begin/end/>` transclusion marker; renders nothing
    # (boundary signal, not content).  Owned element instead of a catch-all
    # HTML strip; the catcher for the honest super-walker (B3).
    "SECTION": lambda raw, inner, ctx, reg: _process_section(raw),
    # ANCHOR — `{{section|…}}` / `{{anchor|…}}` / `{{anchor+|…}}`: Wikisource link targets
    # carried as «ANCHOR:slug|name» (a «SEC» sibling, kind="anchor" so the TOC ignores it);
    # anchor+ also renders its display.  Generated from `_PR_WRAP` below (peel/recurse/wrap):
    # `_anchor_display` peels the anchor+ display slot, `_wrap_anchor` emits the anchors.
    # PAGEQUALITY — `<pagequality level=N user=X />` Wikisource metadata.
    # Previously inside a `<noinclude>` block claimed by NOINCLUDE.  With
    # noinclude wiped in `_transform_text_v2`, this self-closing tag sits
    # naked in body raw; producer renders nothing.
    "PAGEQUALITY": lambda raw, inner, ctx, reg: "",
    # BODY — article-level prose run between extracted elements; the body
    # producer applies markup conversion + body-only finishing.  With BODY
    # owning its bytes as a normal element, article assembly collapses to
    # ordered concatenation of element markers (no body-substrate, no
    # marker-substitution glue layer).
    "BODY": _produce_body,
    # MIRROR_GLYPH — `<span style="…{{mirrorH}}…">content</span>`:
    # a horizontally mirrored glyph (ALPHABET shows ~18 of these for
    # left-right-flipped letters in Etruscan / Italic / Cleonae's E).
    # Producer emits `«MIRROR:content«/MIRROR»` — preserves the mirror
    # SEMANTIC end-to-end so the viewer can apply `transform: scaleX(-1)`.
    # Without this, the catch-all silently dropped the `{{mirrorH}}` CSS
    # and the wrapper-strip removed the `<span>`, leaving glyphs displayed
    # un-mirrored with no signal that they were ever meant to be.
    "MIRROR_GLYPH": lambda raw, inner, ctx, reg:
        f"«MIRROR:{inner.strip()}«/MIRROR»",
}

# Generate the peel/recurse/wrap producers from `_PR_WRAP` — each label is a DATA ROW, not a
# hand-written function.  As families fold in, this loop grows and the dict above shrinks.
for _pr_label in _PR_WRAP:
    _PRODUCER_DISPATCH[_pr_label] = _make_peel_recurse(_pr_label)


# Marker-wrap producers — a composite whose node marker IS its recursed inner, wrapped in a fixed
# (opener, closer).  Each is a DATA ROW, not a function: the handler emits `opener + inner + closer`
# and `produce_tree` substitutes the child markers into `inner` afterward.  (MIRROR_GLYPH strips
# `inner`, so it stays hand-written.)
_MARKER_WRAP = {
    "HIEROGLYPH": ("[hieroglyph: ", "]"),        # <hiero> → the Gardiner-code stub
}


def _make_marker_wrap(label):
    opener, closer = _MARKER_WRAP[label]
    return lambda raw, inner, ctx, reg: f"{opener}{inner}{closer}"


for _mw_label in _MARKER_WRAP:
    _PRODUCER_DISPATCH[_mw_label] = _make_marker_wrap(_mw_label)


# Block-vs-inline marker-wrap producers — like `_MARKER_WRAP`, but the (opener, closer) pair is
# chosen by `ctx.inline` (threaded sticky by `produce_tree`).  A verse / outline at top level is
# a BLOCK (blockquote / <p>-wrapped <li> items); the SAME construct inside a TABLE/REF is INLINE
# (a `cell-verse` span / plain <li>), because that container is decoded wholesale by
# decode_inline.  The producer stamps the distinction into the marker; the render decodes each
# variant mechanically, with no context re-inference.  (POEM's «BR» line breaks ride through
# `inner` either way — only the wrapper differs.  A LIST needs no such variant: `<ol><li>` is
# the same construct in a cell as at top level.)
_BLOCK_INLINE_WRAP = {
    #           BLOCK (opener, closer)         INLINE (opener, closer)
    "POEM":    (("{{VERSE:", "}VERSE}"),       ("{{IVERSE:", "}IVERSE}")),
}


def _make_block_inline_wrap(label):
    (b_open, b_close), (i_open, i_close) = _BLOCK_INLINE_WRAP[label]

    def _produce(raw, inner, ctx, reg):
        opener, closer = (i_open, i_close) if ctx.inline else (b_open, b_close)
        return f"{opener}{inner}{closer}"
    return _produce


for _bi_label in _BLOCK_INLINE_WRAP:
    _PRODUCER_DISPATCH[_bi_label] = _make_block_inline_wrap(_bi_label)


# ── ONE figure/image producer ─────────────────────────────────────────────
# Route the ENTIRE figure/image family through the single unified recursive
# producer.  With one producer, the classifier's figure-label distinctions
# (LAYOUT_WRAPPER vs LEGENDED vs CAPTIONED_FIGURE_INLINE vs IMAGE vs …) no longer
# change the output — every one decomposes to the ground identically — so a
# mis-classification (e.g. CHESS's diagram blocks falling into LAYOUT_WRAPPER)
# is harmless: the catch-all can't botch anything when it's wired where
# everything else is.  The old per-label figure producers (_unwrap_layout_table,
# _process_legended_*, _process_unpaired_figure_group, _process_captioned_figure_inline,
# _process_raw_image, _produce_figure) are dead — and the split IMAGE producers
# (_image_leaf / _captioned_image / _img_float_disentangle / _plain_image_disentangle)
# have since collapsed into the ONE `_process_image` (bare `[[File:]]`/crop/raw → leaf;
# any attached caption → one inline-float `«SPAN»` with the caption centred below the plate).


# ── Independent wikitable predicates ──────────────────────────────────
#
# Each function below is a self-contained "is this MY kind of
# wikitable?" check.  Same signature, same input shape, no knowledge
# of any other predicate.  No predicate is defined as "X but not Y" —
# overlaps are resolved by priority in `_TABLE_PREDICATES`, not by the
# code structure.
#
# Adding a new wikitable kind is one new predicate + one entry in
# the registry.  Removing one is one delete in each.  No edits to
# other predicates.  Entanglement is the source of bugs here, so
# entanglement is what the architecture refuses.
def _is_compound_table_pred(raw: str, inner: str,
                             registry: ElementRegistry | None) -> bool:
    """Data table (header has `border`/`rules`/`class=wikitable`) with
    at least one nested TABLE child.  Compound producer parses the
    parallel-row structure from raw."""
    return _is_compound_table(raw, registry)


def _raw_inner(raw: str) -> str:
    """Peel a wikitable / HTML-table's OWN outer delimiters, returning the
    raw inner bytes (un-placeholderized).  Mirrors ``strip_outer`` for the
    two table flavors the ICL gate sees, kept local so the gate needs no
    shape argument.  Used to compute "at my own level" signals from raw."""
    s = raw.strip()
    if s.startswith("{|"):
        s = re.sub(r"^\{\|[^\n]*\n?", "", s)
        return re.sub(r"\n?\|\}\s*$", "", s)
    m = re.match(r"<table\b[^>]*>", s, re.IGNORECASE)
    if m:
        return re.sub(r"</table>\s*$", "", s[m.end():], flags=re.IGNORECASE)
    return s


_INLINE_GLYPH_ROW_RE = re.compile(r"(?:^|\n)\s*\|-")  # shared row separator
_HIERO_TAG_RE = re.compile(r"<hiero\b", re.IGNORECASE)


def _is_inline_glyph_wrapper(raw: str, inner: str,
                             registry: ElementRegistry | None) -> bool:
    """A `{|…|}` with NO `|-` row separators that carries a `<hiero>` glyph —
    transcriber scaffolding used purely to flow hieroglyphs (and the odd
    glyph-image) inline inside a sentence, not a table.

    STRUCTURAL: the only facts consulted are "has a `<hiero>`" and "has zero
    `|-` rows".  Genuine multi-row hieroglyph reference grids (transliteration,
    acrophony, Hebrew-spelling charts) keep ≥1 `|-` row and are NOT caught.
    Verified corpus-wide 2026-06-02: 93 hiero-bearing tables across EGYPT /
    PHARAOH / SCARAB split cleanly by row count — 88 with 0 rows (all
    inline-flow wrappers), 5 with ≥2 rows (all real grids), nothing with
    exactly 1 (clean gap).  See [[project_inline_glyph_wrapper]]."""
    if not _HIERO_TAG_RE.search(raw):
        return False
    return not _INLINE_GLYPH_ROW_RE.search(inner)


# The only `{|`/`<table>` shapes needing a label OTHER than the plain TABLE
# the one producer gives every table: inline-glyph wrappers and chemistry
# layouts (their producers parse raw bytes / need their own label), with the
# compound-table guard claiming TABLE ahead of chem.  Everything else is the
# TABLE default in `_classify_table`.  (There is no second list any more: the
# post-ICL apparatus that "sub-classified" verse / single-column / poem-wrapper
# / brace / data-signal / rowspan ALL emitted TABLE — pure vestige of the
# pre-collapse per-shape producers — deleted, helpers and all, along with the
# ICL/legend shadow recognizer before it.)
_TABLE_LABEL_PREDS: list[tuple[Callable[
    [str, str, "ElementRegistry | None"], bool], str]] = [
    (_is_inline_glyph_wrapper,   "INLINE_GLYPHS"),
    (_is_compound_table_pred,    "TABLE"),
]


def _classify_table(raw: str, inner: str,
                     inner_registry: ElementRegistry | None) -> str:
    """Classify a wiki table to its producer-dispatch label.

    Two-stage dispatch:

      1. Pre-ICL predicates (DJVU crops, compound tables, chemistry
         layouts) get priority — their producers parse raw bytes or
         need their own label.
      2. Post-ICL predicates: every remaining table shape is labelled
         TABLE, which the one producer decomposes identically.  Figure
         `{|`-tables are de-recognized — a figure is just a table whose
         cells recurse to image + prose, no separate family gate.

    Adding a new wikitable kind: add a predicate + entry to the
    appropriate list.
    """
    for predicate, label in _TABLE_LABEL_PREDS:
        if predicate(raw, inner, inner_registry):
            return label
    # Every remaining `{|`/`<table>` is one TABLE: the producer decomposes all
    # shapes identically, so there is no sub-distinction to draw.  (The post-ICL
    # predicate apparatus — verse / single-column / poem-wrapper / brace /
    # data-signal / rowspan — ALL emitted this same TABLE label; pure vestige of
    # the pre-collapse per-shape producers, deleted along with its helpers.)
    return "TABLE"


# ── Image-layout subclassification ────────────────────────────────────
#
# Layout wikitables wrapping a single image fall into a few structural
# subclasses we recognize explicitly. Each subclass has a dedicated
# handler that emits `{{IMG:filename|caption}}` plus, when applicable,
# `{{LEGEND:…}LEGEND}` for the structured legend. Classes:
#
#   IMG_INLINE_LEGEND  — image cell + same-line `||` legend items;
#                        caption in a `|colspan=N|…Fig.` row below.
#                        Example: ABBEY vol 1 p. 43 (Fig. 1, Santa Laura).
#   IMG_MULTICOL_LEGEND — image row + caption row + subsequent rows of
#                         `||`-separated (label, text) pairs that need
#                         re-sorting into alphabetic reading order.
#                         Example: ABBEY vol 1 p. 46 (Fig. 5, Cluny).
#   IMG_POEM_LEGEND    — outer table wraps image + caption + a nested
#                        POEM-only layout table (left/right columns of
#                        `<poem>` legends with `{{csc|…}}` subheadings).
#                        Example: ABBEY vol 1 p. 44 (Fig. 3, St Gall).
#
# Anything that doesn't match falls back to the generic layout unwrap
# logic further down.


# Accepts legend labels like:
#   A              single letter
#   P₁             letter + subscript
#   X₁X₁           repeated letter-subscript pair (Abbey_3 X₁X₁, X₂X₂)
#   c,c            comma-separated repeats (Abbey_3 "c,c. Mills.")
#   k,k,k          same, 3 entries
#   1              single digit (Fig. 9 Kirkstall Abbey)
#   10             multi-digit (Fig. 10 Fountains third column)
#   16-19          inclusive range (Fig. 9 "16-19. Uncertain…")
#   c.c            dotted compound abbreviation (HYDROMEDUSAE Fig. 30
#                    "c.c,  Circular canal.")
#   st.c           similar
# Label must start AND end with an alphanumeric; internal chars may
# include letters, digits, subscript chars, a hyphen (for ranges),
# or a period (for compound abbreviations).
# The trailing `.` is required (legends always use "L. text" form).

# Same shape but with an italic-wrapped label.  ARACHNIDA Fig. 31
# uses ``''d'', Chelicera. || ''ad'', Muscle…`` — every cell is a
# complete (italic-label, text) entry instead of an alternating
# label/text pair.
# Strict validator for a parsed legend label — rejects "Steiner," and
# similar chemist-name false positives while accepting "A", "P₁",
# "X₁X₁", "c,c", "k,k,k", "1", "10", "16-19", "c.c", "st.c", etc.
#
# Also accepts multi-word italicized biological abbreviations
# (HYDROMEDUSAE Fig. 30 "c.c,  Circular canal.", SPONGES Fig. 2
# "cl. osc.,  Closed osculum.", etc.) — up to ~20 chars, made of
# short alphanumeric words separated by periods or spaces.

# Latin ligatures used in biological abbreviations (œsophagus, æ for
# ae in taxonomic names) — fold to ASCII so legend-label validation
# accepts them (TUNICATA Fig. 5: `œ` for Oesophagus, `œa` for
# Oesephageal aperture).


# Matches a `Fig. N.` / `Plate N.` caption anywhere in a string.
# Allows up to 10 chars of punctuation/whitespace between `Fig` and
# the number so variants like `{{sc|Fig}}. 8` (period AFTER the `}}`)
# still match.

# Prose-legend entry: `LABEL, text.` or `LABEL. text.` chunk where
# LABEL is a short alphanumeric token (possibly Roman numeral).

# Static lookup: (volume, page) → chart image filename

# ── Public API ────────────────────────────────────────────────────────

def process_elements(text: str,
                     context: ElementContext) -> str:
    """Extract, process, and reassemble all embedded elements.

    Walker–classifier–producer pipeline.  The classifier drives
    recursion: at each level it strips the shape's outer delimiters,
    asks the walker for one-level extracts of the inner, recursively
    classifies each child, then decides its own label.  The producer
    pass walks the classified tree bottom-up emitting markers.

    With BODY as its own element shape, the walker emits SHAPE_BODY for
    every residual prose run between extracted elements; the BODY
    producer (registered like any other) emits its bytes as-is.
    Article assembly is then pure ordered concatenation of element
    markers — no body-substrate, no marker-substitution glue layer.

    Args:
        text: raw wikitext (may contain tables, images, footnotes, etc.)
        context: per-article ElementContext (volume / page used for
            score and chart-image lookups).

    Returns:
        text with all embedded elements processed to their final form
    """
    return process_elements_tree(text, context)[0]


def process_elements_tree(
    text: str,
    context: ElementContext,
) -> tuple[str, dict]:
    """Walk + classify + produce, returning BOTH the assembled body and the
    element tree.

    `tree` is the top-level registry of ClassifiedElement records — each with
    its children populated and `marker` set by the producer pass, keyed by
    placeholder in walker source order.  Consumers that read elements off the
    structure (the export reading TITLE / PAGE / «LN» off the tree instead of
    reparsing the flattened body) use this; callers that only need the body
    call `process_elements`, which is exactly this minus the tree.
    """
    from wikikit.pipeline.stages.elements._classifier import (
        classify_article,
        produce_tree,
        substitute_top_level_markers,
    )
    from wikikit.pipeline.stages.elements._ref import resolve_ref_bodies

    # Walk + classify (one mutually-recursive pass): the placeholderized body
    # plus a tree of ClassifiedElement records — each knows its label, raw
    # bytes, inner text, and inner registry of classified children.  With
    # BODY-wrap on, the placeholderized text is placeholders only.
    placeholderized_text, tree = classify_article(text)

    # Order top-level nodes by DOCUMENT position — their placeholder's spot in the
    # placeholderized text — not walker EXTRACTION order.  The outline pre-pass (and any
    # pre-extraction) registers elements out of reading order, so `tree` as built is NOT
    # document-ordered.  `substitute`/`produce` place each node by its own placeholder and
    # are order-independent (body stays byte-identical); a document-order consumer — the
    # tree render — needs reading order, so make the tree carry it.
    tree = {ph: tree[ph] for ph in sorted(tree, key=placeholderized_text.find)}

    # Gather named / continuation footnotes ONCE per article (resolve_ref_bodies' own
    # contract — "runs once per article").  A definition, its `<ref name=X/>` reuses, and its
    # `<ref follow=X>` continuations can each live ANYWHERE in the article, so the gather is
    # only meaningful over the whole tree.  `ref_bodies is None` marks the top-level article
    # call; every nested process_elements (a FRAME's content, a bare styler, a `main other`)
    # already carries this article-wide map in its threaded context and INHERITS it — it must
    # not re-gather its own fragment (that per-fragment gather WAS the styler-local footnote
    # scope, the flattener-era bug).  Threaded into a COPY so the caller's context is untouched.
    context = _dc_replace(context)
    if context.ref_bodies is None:
        context.ref_bodies = resolve_ref_bodies(tree, context)

    # Produce: bottom-up over the tree; child markers substituted into each
    # producer's output by the framework.
    produce_tree(tree, context)

    # Reassemble: substitute markers into the placeholder-only text — ordered
    # concatenation of element markers in walker source order.
    body = substitute_top_level_markers(placeholderized_text, tree)

    # THE PIPE ESCAPE IS DECODED HERE, once, because here is where it stops being
    # ambiguous.  `&vert;` is what a Wikisource editor writes for a literal `|`
    # inside a wikitable, where a bare `|` would be a CELL SEPARATOR — the pipe's
    # analogue of `&lt;`.  Decoding it in preprocess forged separators out of
    # content and shattered PURIN's chemistry rows; keeping it forever would ship
    # a visible `&vert;`, since the render escapes the `&`.  So it survives the
    # walk and is decoded after all structural parsing is done — which is not a
    # cleanup pass but the moment an escape is FOR
    # ([[feedback_total_functions_not_cleanup_passes]]).  255 occurrences, 206 of
    # them inside a wikitable.
    body = decode_pipe_entities(body)
    return body, tree
