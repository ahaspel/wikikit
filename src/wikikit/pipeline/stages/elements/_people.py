"""References to people, stamped in a book whose articles are lives — post-walk.

"William Herbert, third earl of Pembroke (1580-1630) [q. v.]": the dates and the
title that tell him from eight others stand between his name and the cue, some
of them in markers of their own, so this reads the WALKED body, as `_book_refs`
does.  ``«LN[person]:clue|name«/LN»``: the name as printed, and every word that
says whose it is (`xrefs.people.named`); the export asks `PeopleIndex` who.
"""
from __future__ import annotations

import re
from functools import lru_cache

from wikikit.markers import MARKER_TOKEN_RE
from wikikit.pipeline.stages.elements._link import ln_marker
from wikikit.pipeline.stages.elements._references import _bracketed
from wikikit.xrefs.people import named

_REACH = 400        # raw characters back from the cue: a name, its dates and titles
#: a link just before the cue, or before the dates it is followed by, is the reference
_LINKED = re.compile(r"«/LN»(?:«/[A-Z]+»|[\s,]|\([^()]*\))*\Z")
#: what no name reaches across
_EDGE = re.compile(r"«P»|«/LN»|«/TITLE»|«/?(?:TD|TR|TABLE|FN|CTR|BR)\b[^»]*»|\x01|\x03")


@lru_cache(maxsize=8)
def _pattern(cues) -> re.Pattern:
    return re.compile("|".join(f"(?P<c{i}>{_bracketed(c.mark)})" for i, c in enumerate(cues)))


def stamp_people(body: str) -> str:
    """The people a book of lives refers to, each stamped."""
    from wikikit.corpora import current_corpus
    book = current_corpus()
    cues = tuple(c for c in book.reference_cues if c.name == "before")
    if not book.articles_are_people or not cues:
        return body
    out, done, past = [], 0, 0
    for cue in _pattern(cues).finditer(body):
        lo, hi, past = max(past, cue.start() - _REACH), cue.start(), cue.end()
        near = body[lo:hi]
        if _LINKED.search(near):
            continue
        edges = [m.end() for m in _EDGE.finditer(near)]
        lo += edges[-1] if edges else 0
        plain, at = _unmarked(body, lo, hi)
        who = named(plain)
        if who is None:
            continue
        a, b = at[who.start], at[who.end - 1] + 1
        name = body[a:b]
        if len(re.findall(r"«[A-Z]", name)) != len(re.findall(r"«/", name)):
            continue                                   # half in small capitals: left as it is
        volumes = cues[int(cue.lastgroup[1:])].volumes
        clue = re.sub(r"[|#«»]", " ", who.clue) + (f" [{volumes[0]}-{volumes[-1]}]" if volumes else "")
        out += [body[done:a], ln_marker(clue, name, kind="person")]
        done = b
    return "".join(out) + body[done:]


def _unmarked(body: str, lo: int, hi: int) -> tuple[str, list[int]]:
    """The text between, its markers out, and where each character stood."""
    chars, at, i = [], [], lo
    for m in [*MARKER_TOKEN_RE.finditer(body, lo, hi), None]:
        end = m.start() if m else hi
        chars.append(body[i:end])
        at += range(i, end)
        i = m.end() if m else hi
    return "".join(chars), at
