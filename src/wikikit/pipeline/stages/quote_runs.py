"""MediaWiki bold/italic quote-run → internal ``«B»``/``«I»`` marker conversion.

Extracted verbatim from the deleted per-page ``prepare_wikitext`` stage; now a
helper that ``preprocess`` (the single source-prep step) calls on the joined
stream.  Line-scoped (see ``_convert_quote_runs``), so the conversion is
leaf-local — identical result whether run per-page or on the concatenation.
"""
from __future__ import annotations

import re

import mwparserfromhell as _mwp


_QUOTE_RUN_HINT = re.compile(
    r"''|<(?:[biu]|em|chem)[>\s/]|\{\{bold\|", re.IGNORECASE)

# The inline emphasis/decoration HTML tags this stage owns, each → its marker
# pair.  `mwparserfromhell` does the STRUCTURAL work (it only yields a Tag for a
# BALANCED `<name>…</name>`, so a lone unbalanced `<consul;>` / math `<t>` is
# never a tag and stays literal); this map only names the render semantics of a
# recognized tag.  `i`/`em` are the italic family, `b` the bold, `u` the
# underline — the complete set of inline presentational tags that actually occur
# unhandled in the (static) corpus (`em`×17, `u`×31; `strong`/`s`/`strike` never
# appear, so they are not dead-mapped).  `<sub>`/`<sup>` are NOT here — they ride
# the size/script render path already; `<div>`/`<span>` are the walker's styled-
# wrapper job.  Extending this map is how a newly-surfaced inline styler is
# carried — never a render-layer un-escape.

_INLINE_TAG_MARKERS: dict[str, tuple[str, str]] = {
    "i": ("«I»", "«/I»"), "em": ("«I»", "«/I»"),
    "b": ("«B»", "«/B»"),
    "u": ("«SPAN[style:text-decoration:underline]»", "«/SPAN»"),
    # `<chem>` is the mhchem extension tag — a FORMULA, which MediaWiki RENDERS
    # rather than displays.  We have no chemistry renderer, so it maps to an
    # EMPTY marker pair: recognized, tags consumed, formula kept as text.  UREA
    # shipped a visible `&lt;chem&gt;K4Fe(NC)6-&gt;KCNO…&lt;/chem&gt;` and now
    # shows `K4Fe(NC)6->KCNO->NH4CNO->CO(NH2)2`.
    #
    # STATED LOSS, not a silent one: the subscripts mhchem would set are not
    # recovered — only the tag noise is removed.  It rides HERE rather than as a
    # preprocess strip because it is EB1911 presentation, not Wikisource chrome,
    # and the two-places rule puts presentation in recognition
    # ([[feedback_transform_only_two_places]], [[feedback_strip_only_editorial]]).
    # One pair corpus-wide, which is why it is a map entry and not a producer
    # ([[feedback_smallest_producer_max_instances]]).
    "chem": ("", ""),
}


# Stands in for a newline INSIDE an inline tag pair while the text is split
# into lines for quote-run scoping, then restored verbatim before return — so
# the stream the next stage sees is byte-identical apart from the markers this
# function exists to emit.  Distinct from the table sentinels (0x02 _NLBLOCK,
# 0x03 _PH, 0x04 _PIPE_ESCAPE, 0x05 _CELL_NL) and the page scaffold (0x01); a
# stray one is caught by the leak oracle's control-sentinel check.
_TAG_NL = "\x06"
_MULTILINE_INLINE_TAG_RE = re.compile(
    r"<(i|b|em|u)\b[^>]*>(?:(?!</?\1\b).)*?</\1\s*>", re.DOTALL | re.IGNORECASE)


# An apostrophe `_balance` reads out of a quote run, while the line is parsed.
_APOSTROPHE = "\x07"
_QUOTE_RUN = re.compile(r"'{2,}")


def _left_open(sizes: list[int]) -> list[int] | None:
    """What runs of these sizes leave open (2 italic, 3 bold, 5 both), each
    closing what was opened last; None where two cross."""
    open_ = []
    for n in sizes:
        if n == 5:
            if not open_:
                open_ = [5]
            elif open_ == [5] or sorted(open_) == [2, 3]:
                open_ = []
            else:
                return None
        elif open_ and open_[-1] == 5:              # '''''x''' y'': the five was both
            open_ = [5 - n]
        elif open_ and open_[-1] == n:
            open_.pop()
        elif n in open_:
            return None
        else:
            open_.append(n)
    return open_


def _balance(line: str) -> str:
    """A line whose bold and italic runs are BOTH odd in number, balanced as
    MediaWiki's ``doQuotes`` balances it: one ``'''`` was an apostrophe and an
    italic mark — ``''Merchant Taylors'''``, ``the ''Daily Telegraph'''s``.
    Left alone, the bold never closes and the italics after it are inverted.

    MediaWiki's order: the first run after a one-letter word, else the first
    after a longer word, else the first after a space.  Ours differs in one
    thing: the run must close an italic that stands open, or open one the next
    run closes, and every mark must then pair.  MediaWiki would break a sound
    ``'''headword'''`` because of a stray ``''`` later on its line; such a
    line is left as it stands."""
    runs = list(_QUOTE_RUN.finditer(line))
    sizes = [{2: 2, 3: 3, 4: 3}.get(len(m.group(0)), 5) for m in runs]
    if not (sum(n != 3 for n in sizes) % 2 and sum(n != 2 for n in sizes) % 2):
        return line

    def rank(k):
        before = line[:runs[k].start()]
        return 2 if before[-1:] == " " else 0 if before[-2:-1] == " " else 1

    for k in sorted((k for k, m in enumerate(runs) if len(m.group(0)) == 3), key=rank):
        before = _left_open(sizes[:k])
        fits = before == [2] or (before == [] and sizes[k + 1:k + 2] == [2])
        if fits and _left_open(sizes[:k] + [2] + sizes[k + 1:]) == []:
            m = runs[k]
            return line[:m.start()] + _APOSTROPHE + "''" + line[m.end():]
    return line


def _convert_quote_runs(text: str) -> str:
    """Convert MediaWiki bold/italic quote-run markup to internal markers.

    Line-scoped, matching MediaWiki's ``doQuotes`` algorithm: the PHP
    source literally splits its input on ``\\n`` and runs the bold /
    italic pair-matcher per line.  We do the same — split on ``\\n``,
    feed each line to ``mwparserfromhell`` independently, replace
    italic / bold ``Tag`` nodes with ``«I»…«/I»`` / ``«B»…«/B»`` in
    place, join.

    Line-scoping prevents the cascade bug where one unbalanced
    ``'''`` (typically a transcription typo like ``''The Fishmongers'''``
    on vol 28 p403) pairs with the opening ``'''`` of a later heading
    and inverts every quote-run between them — eating articles like
    WATER-SCORPION, WATERSHED, WATERSPOUT, WHEAT.  In MediaWiki those
    typos render the affected line ugly but don't spill onto adjacent
    lines; we now match that behavior.

    Within a single line we use mwparserfromhell's AST in place: each
    italic / bold ``Tag`` node is replaced with marker text.
    Templates, wikilinks, wiki-tables, refs, math, HTML tags etc. are
    left untouched.  In-place mutation (vs. recursive node
    reconstruction) preserves wiki-table syntax — the previous
    walker-based version round-tripped ``{|…|}`` to
    ``<table>…</table>``, killing the ``\\n\\n`` boundary that
    detect_boundaries needs before each subsequent bold heading.

    Runs once over the joined stream in ``preprocess`` so every downstream
    stage sees ``«B»``/``«I»`` instead of ``'''``/``''``.

    Replaces the previous regex-based ``_convert_bold_italic`` in
    ``body_text.py`` which couldn't handle:
      * 4-quote / 5-quote runs per MediaWiki's algorithm
      * Quote-runs inside templates / wikilinks / refs
      * The ``'''X''. (''Y''). ''Z'''`` mismatch pattern (ARACHNIDA
        Sub-Class II)
      * HTML ``<b>``/``<i>`` tags (which never had ``'''`` to match against)
    """
    # Mask <ref>...</ref> blocks before line-splitting.  Some refs
    # contain multi-line disambiguation notes embedded INSIDE a bold
    # heading (e.g. vol 20 ODO OF BAYEUX:
    #   '''ODO<ref>{multi-line note}</ref> OF BAYEUX'''
    # ).  Without masking, the line-splitter chops the bold span
    # across newlines inside the ref, leaving each line with an
    # unbalanced `'''` so the conversion gives up.  Masking collapses
    # the ref to a single token, line-scoping operates on a ref-free
    # version, then we restore.
    _refs: list[str] = []

    def _mask(m: re.Match) -> str:
        # Convert quote-runs INSIDE the ref before masking, so italics
        # like `''Ency. Bib.''` in citations become `«I»Ency. Bib.«/I»`
        # at the same time as italics in the main prose.  Without this,
        # ref-internal italics never see the converter (they sit
        # behind the mask) and emerge as stray `''…''` in the final
        # body — visible as ~2,000 stray_wiki_italic flags.
        ref_text = m.group(0)
        converted_lines = []
        for line in ref_text.split("\n"):
            if _QUOTE_RUN_HINT.search(line):
                converted_lines.append(_convert_quote_runs_line(line))
            else:
                converted_lines.append(line)
        _refs.append("\n".join(converted_lines))
        return f"«REFMASK:{len(_refs)-1}»"

    masked = re.sub(r"<ref[^/>]*>[\s\S]*?</ref>", _mask, text)

    # An HTML inline tag pair may SPAN A LINE BREAK, and line-scoping is the
    # wrong rule for it.  Line-scoping mirrors MediaWiki's `doQuotes`, which
    # really does split on `\n` — but `doQuotes` handles the APOSTROPHE runs.
    # `<i>`/`<b>`/`<em>` go through the HTML sanitizer instead, which spans
    # lines, so `<i>Metaphysical\nmaterialism</i>` is italic on Wikisource and
    # arrived here as two unbalanced halves that converted to nothing and shipped
    # as visible `&lt;i&gt;` (METAPHYSICS, PAINTING, TRIGONOMETRY, SCOTT).
    #
    # Masked the same way `<ref>` is, rather than by relaxing the matcher: the
    # per-line pass finds tags STRUCTURALLY via mwparserfromhell, which yields a
    # Tag only for a balanced pair — that is what keeps a lone `<Secundus>` from
    # converting — and hiding the newline preserves that instead of trading it
    # for a DOTALL regex.
    _nl: list[str] = []

    def _hold_newlines(m: re.Match) -> str:
        if "\n" not in m.group(0):
            return m.group(0)
        _nl.append(m.group(0))
        return m.group(0).replace("\n", _TAG_NL)

    masked = _MULTILINE_INLINE_TAG_RE.sub(_hold_newlines, masked)

    out = []
    for line in masked.split("\n"):
        # Cheap optimization: most lines have no quote-runs.  Skip
        # the parse + filter cycle for those.
        if not _QUOTE_RUN_HINT.search(line):
            out.append(line)
            continue
        out.append(_convert_quote_runs_line(line))
    converted = "\n".join(out)

    # Put the held newlines back — the stream must be byte-identical outside
    # the markers this function exists to emit.
    if _nl:
        converted = converted.replace(_TAG_NL, "\n")

    # Restore the masked refs.
    if _refs:
        converted = re.sub(
            r"«REFMASK:(\d+)»",
            lambda m: _refs[int(m.group(1))],
            converted,
        )
    return converted


def _convert_quote_runs_line(line: str) -> str:
    """Convert italic/bold/emphasis/underline tags in a SINGLE line of wikitext.

    Quote-run pairing is therefore line-scoped: a stray ``'`` at the
    end of one line cannot pair with markup on a later line.  Also
    converts ``{{bold|X}}`` template (used by ~7 articles in EB1911
    including SPARKS, JARED vol 25 p629) to the same ``«B»…«/B»``
    marker as wikitext / HTML bold.  HTML inline stylers ride
    ``_INLINE_TAG_MARKERS`` — `<i>`/`<em>` → «I», `<b>` → «B»,
    `<u>` → an underline «SPAN» — recognized structurally (a Tag is only
    yielded for a balanced pair), so a lone `<Secundus>` never converts.
    """
    parsed = _mwp.parse(_balance(line))
    # First pass: convert any `{{bold|X}}` templates to the same
    # `«B»X«/B»` form so the rest of the rule treats them uniformly
    # with `'''X'''` and `<b>X</b>`.
    for tpl in parsed.filter_templates(recursive=True):
        if str(tpl.name).strip().lower() == "bold" and tpl.params:
            inner = str(tpl.params[0].value)
            try:
                parsed.replace(tpl, f"«B»{inner}«/B»")
            except ValueError:
                continue
    # Iterate to fixed-point: replacing a tag changes the tree, so a
    # newly-exposed inner tag (e.g. italic inside what was a bold
    # span) needs another pass.  In practice MediaWiki bold/italic
    # don't nest, so one pass is almost always enough — but the
    # loop is cheap insurance.
    while True:
        tags = [t for t in parsed.filter_tags(recursive=True)
                if str(t.tag).lower() in _INLINE_TAG_MARKERS]
        if not tags:
            break
        for tag in tags:
            open_m, close_m = _INLINE_TAG_MARKERS[str(tag.tag).lower()]
            # ``tag.contents`` is a Wikicode whose ``str()`` emits
            # the original wikitext slice intact — including any
            # nested templates, wikilinks, etc.
            inner = str(tag.contents)
            replacement = f"{open_m}{inner}{close_m}"
            try:
                parsed.replace(tag, replacement)
            except ValueError:
                # Tag may have already been removed by a previous
                # replacement in this iteration (rare; happens when
                # the same Tag object appears under multiple parents
                # via aliasing).  Skip and continue.
                continue
    return str(parsed).replace(_APOSTROPHE, "'")
