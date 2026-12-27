"""Where a book points at another of its articles, read in the text producers.

The BOOK lists its cues (`Corpus.reference_cues`: "(q.v.)", "see", "[q. v.]");
this module does the rest, the same for every book: finds each cue however it
is set, takes the words it governs, splits a list of names, and passes over a
name already linked.  Which article the words mean is the resolver's business.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import NamedTuple

from wikikit.pipeline.stages.elements._link import ln_marker
from wikikit.xrefs.cues import ReferenceCue


class _Cues(NamedTuple):
    """One book's cues as patterns; None where it has none of the kind."""
    before: re.Pattern | None
    after: re.Pattern | None
    small_caps: re.Pattern | None


def _phrase(mark: str) -> str:
    """A cue's words, its first letter in either case.  Spaces are any run of
    them; one may stand after a stop within an abbreviation ("q. v.").  A cue
    ending in "article" is read in "the articles", "the article on"."""
    noun = mark.endswith(" article")
    mark = mark.removesuffix(" article")
    pattern = "".join(
        r"\s+" if ch == " " else r"\.\s?" if ch == "." and mark[i + 1:i + 2].isalpha()
        else f"[{ch.upper()}{ch}]" if i == 0 else re.escape(ch)
        for i, ch in enumerate(mark))
    return pattern + (r"(?=\s+articles?\b)" if noun else "")


def _bracketed(mark: str) -> str:
    """"(q.v.)": plain, in italics within its brackets or without, the last
    stop inside the italics or after them, and those of the name closed."""
    abbr, more = re.fullmatch(r"((?:[a-z]\.\s?)+)(.*)", mark[1:-1]).groups()
    inner = r"\.\s?".join(re.escape(part) for part in re.sub(r"\s+", "", abbr).removesuffix(".").split("."))
    # "[q. v. Suppl. II]": the words after it, their stops now and then left out
    more = "".join(r"\s*" + re.escape(w).replace(r"\.", r"\.?") for w in more.split())
    return (rf"(?:«/I»)?\s*(?:«I»)?{re.escape(mark[0])}(?:«I»)?{inner}"
            rf"(?:\.«/I»|«/I»\.|\.){more}{re.escape(mark[-1])}(?:«/I»)?")


def _any(patterns) -> str:
    """Longest first: "see also" before "see"."""
    return "|".join(sorted(patterns, key=len, reverse=True))


@lru_cache(maxsize=8)
def _compiled(cues: tuple[ReferenceCue, ...], people: bool) -> _Cues:
    # a book of lives reads the names at its cues whole (`_people`)
    if people:
        return _Cues(None, None, None)
    before = [_bracketed(c.mark) for c in cues if c.name == "before"]
    after = [_phrase(c.mark) for c in cues if c.name == "after" and not c.small_caps]
    caps = after + [_phrase(c.mark) for c in cues if c.small_caps]
    return _Cues(
        re.compile(_any(before)) if before else None,
        re.compile(rf"\b(?P<cue>{_any(after)})(?P<gap>\s+)"
                   r"(?P<lead>(?:the\s+)?(?:articles?\s+(?:on\s+)?)?)"
                   r"(?P<win>[^«»\x01\x03|.;:!?()\n]{1,80})") if after else None,
        re.compile(rf"\b(?P<cue>{_any(caps)})\s+"
                   r"(?:the\s+)?(?:articles?\s+(?:on\s+)?)?$") if caps else None)


def _cues() -> _Cues:
    from wikikit.corpora import current_corpus
    book = current_corpus()
    return _compiled(book.reference_cues, book.articles_are_people)


def stamp_references(text: str, prev_marker: str = "") -> str:
    """Every reference this run of text makes, stamped for the resolver.
    `prev_marker`: what stands before the run."""
    return _stamp_section_headings(
        stamp_names_after(stamp_names_before(text, prev_marker)), prev_marker)


# THE NAME BEFORE THE CUE: "(q.v.)" says that the preceding words name an article.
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


def stamp_names_before(text: str, prev_marker: str = "") -> str:
    """`prev_marker`: what stands before this run — a link, as often as not,
    for a link is an element of its own and the run begins after it."""
    cues = _cues().before
    if cues is None:
        return text
    out, at = [], 0
    for cue in cues.finditer(text):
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


# THE NAME AFTER THE CUE (see/cf./compare): an EDITORIAL pointer whose window
# runs FORWARD.  The same dumb-total discipline — literal cue token,
# clause-bounded window — with two lexical gates the old extractor's armor is reduced to:
#   * the window must start with a CAPITAL (every old pattern required it; the
#     verb "see" in running prose points at lowercase clauses);
#   * an enumerated window splits into segments on `,` / ` and ` — each
#     capital-led segment is its own reference ("(See Mechanics and
#     Hodograph.)" → two stamps).
# «I» being a boundary char gives the bibliographic gate for free: a cited work
# is italicized, so "See «I»Geschichte…«/I»" yields an empty window — no stamp.
# This stamp runs AFTER that of the names before, whose markers are boundaries here.
# Kind [see] / [see_also] carries the UNTRUSTED abstain-default policy
# (`resolve_see`: substantial tight match + shared source-topic, else strip).
_SEE_SEG_SPLIT_RE = re.compile(r"(,|\s+and\s+)")
# A window ending at a period that a chapter or section number follows is a
# CITATION, its last words an abbreviated author or book: "cf. Herod. vi. 49"
# (Herodotus, linked to HEROD 17 times), "cf. John vii. 20" (the Gospel, linked
# to Pope JOHN VII), "cf. Dan. vii. 8", "cf. Eccles. xii. 5" — 2026-11-01.  The
# window stops at the period, so only what follows it tells; that segment is
# not a reference.
_SEE_CITED_AFTER_RE = re.compile(r"\.\s+(?:[ivxlcdm]+\.|\d)")
# THE NAME IN SMALL CAPITALS: the same cue, ending the LEFT NEIGHBOUR of a small-capitals styler: the book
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
# manufactured …") they say nothing, and the book lists them apart
# (`ReferenceCue.small_caps`).
# Of the links Wikisource's editors put on the supplied pages, 42 were such
# names, behind cues this did not know (2026-10-11).
# An enumeration's separator, and a small-caps name stamped just before it —
# a semicolon too: "see ARTIODACTYLA; HIPPOPOTAMUS; PECCARY".
_SEE_ENUM_SEP_RE = re.compile(r"[,;]\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+")
_SEE_NAME_STAMPED_RE = re.compile(r"«SC»«LN\[(?P<kind>see|see_also)\]:[^«]*«/LN»«/SC»$")


def stamp_names_after(text: str) -> str:
    cues = _cues().after
    if cues is None:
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
    return cues.sub(_stamp, text)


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


def stamp_small_caps_name(body, spec, ctx):
    """A cross-reference's name, printed in small capitals after a see/cf./
    compare cue ("see {{sc|Hydromechanics}}"): stamped as the see window would
    stamp it, INSIDE the small capitals — the shape the source's own linked
    ones take ({{sc|{{1911link|X}}}}).  The cue is the left neighbour's
    (`ctx.prev_marker`); a centred small-caps heading, or content already
    holding a marker (a link the source made), is left as it is.  Same kind,
    same untrusted resolve policy as every see stamp."""
    cues = _cues().small_caps if ctx is not None else None
    if cues is None:
        return body
    name = body.strip()
    if (not spec.get("sc") or spec.get("ctr") or not name[:1].isalpha()
            or "«" in name or "\x01" in name or len(name) > 80):
        return body
    m = cues.search(ctx.prev_marker or "")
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
