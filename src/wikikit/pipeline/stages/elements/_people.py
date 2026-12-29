"""References to people, stamped in a book whose articles are lives — post-walk.

"William Herbert, third earl of Pembroke (1580-1630) [q. v.]": the dates and the
title that tell him from eight others stand between his name and the cue, some
of them in markers of their own, so this reads the WALKED body, as `_book_refs`
does.  "[See Talbot, Richard de, second Baron Talbot]" names him as his article
is filed, in small capitals.  ``«LN[person]:clue|name«/LN»``: the name as printed, and every word that
says whose it is (`xrefs.people.named`); the export asks `PeopleIndex` who.
"""
from __future__ import annotations

import re
from functools import lru_cache

from wikikit.markers import MARKER_TOKEN_RE, markers_to_text
from wikikit.pipeline.stages.elements._link import ln_marker
from wikikit.pipeline.stages.elements._references import _bracketed
from wikikit.xrefs.people import named

_REACH = 400        # raw characters back from the cue: a name, its dates and titles
#: a link just before the cue, or before the dates it is followed by, is the reference
_LINKED = re.compile(r"«/(?:LN|AL)»(?:«/[A-Z]+»|[\s,]|\([^()]*\))*\Z")
#: what no name reaches across
_EDGE = re.compile(r"«P»|«/(?:LN|AL)»|«/TITLE»|«/?(?:TD|TR|TABLE|FN|CTR|BR)\b[^»]*»|\x01|\x03")


@lru_cache(maxsize=8)
def _pattern(cues) -> re.Pattern:
    return re.compile("|".join(f"(?P<c{i}>{_bracketed(c.mark)})" for i, c in enumerate(cues)))


def stamp_people(body: str) -> str:
    """The people a book of lives refers to, each stamped."""
    from wikikit.corpora import current_corpus
    book = current_corpus()
    if not book.articles_are_people:
        return body
    return _stamp_named(_stamp_filed(body, book.reference_cues), book.reference_cues)


#: a name in small capitals within "[See …]", and what is said after it, up to the next
_FILED = re.compile(r"«SC»(?P<name>[^«»]+)«/SC»(?P<after>(?:(?!«SC»[^«»,]+,|;|«LN)[^\]])*)")
_LEAD = r"\s*(?:«/I»)?\s+(?:also\s+|under\s+|art\.\s+|article\s+)*(?=«SC»)"
#: an italic word other than "d." makes it a citation: "Walpole, Letters, v. 63"
_CITED = re.compile(r"«I»(?!\s*(?:d|b|fl|ob)\b)")


@lru_cache(maxsize=8)
def _pointers(marks) -> re.Pattern:
    return re.compile("|".join(rf"{re.escape(m[0])}\s*(?:«I»)?(?i:{re.escape(m[1:])}){_LEAD}" for m in marks))


def _stamp_filed(body: str, cues) -> str:
    """The names "[See …]" gives, as their articles are filed."""
    marks = tuple(c.mark for c in cues if c.name == "after" and c.small_caps)
    if not marks:
        return body
    out, done = [], 0
    for cue in _pointers(marks).finditer(body):
        close = body.find("]" if cue[0][0] == "[" else ")", cue.end())
        if cue[0][0] == "(":                     # "(see Pitt, George (1722-1803))"
            while 0 <= close and body.count("(", cue.end(), close) > body.count(")", cue.end(), close):
                close = body.find(")", close + 1)
        if not cue.end() < close < cue.end() + 1500:
            continue
        if 0 <= (again := body.find(cue[0][0], cue.end(), close)) and cue[0][0] == "[":
            close = again                        # its own bracket was never closed
        for m in _FILED.finditer(body, cue.end(), close):
            if _CITED.search(m["after"]) or (
                    body.rfind("«LN", 0, m.start()) > body.rfind("«/LN»", 0, m.start())):
                continue                                   # a book's author; or a link already
            surname, *rest = [p.strip(" .") for p in m["name"].split(",")]
            forename = rest.pop(0) if rest else ""
            said = " ".join([*rest, MARKER_TOKEN_RE.sub("", m["after"])])
            clue = "filed: " + f"{forename} {surname}".strip() + "; " + re.sub(r"[|#\s]+", " ", said).strip(" ,.;")
            a, b = m.start("name"), m.end("name")
            out += [body[done:a], ln_marker(clue + _within(said, cues), m["name"], kind="person")]
            done = b
    return "".join(out) + body[done:]


def _within(said: str, cues) -> str:
    """"Broadhead, William, Suppl.": the volumes that word names."""
    for c in sorted(cues, key=lambda c: -len(c.mark)):
        if c.volumes and (word := re.search(r"[A-Z].*", c.mark[1:-1])) and word[0].rstrip(".") in said:
            return _in_volumes(c)
    return ""


def _in_volumes(cue) -> str:
    """How a clue says which volumes its cue points to."""
    return f" [{cue.volumes[0]}-{cue.volumes[-1]}]" if cue.volumes else ""


def _stamp_named(body: str, listed) -> str:
    """The name each "[q. v.]" follows."""
    cues = tuple(c for c in listed if c.name == "before")
    if not cues:
        return body
    out, done, past = [], 0, 0
    for cue in _pattern(cues).finditer(body):
        lo, hi, past = max(past, cue.start() - _REACH), cue.start(), cue.end()
        near = body[lo:hi]
        if _LINKED.search(near) or near.rfind("«LN") > near.rfind("«/LN»"):
            continue                                       # the link is the reference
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
        clue = re.sub(r"[|#«»]", " ", who.clue) + _in_volumes(cues[int(cue.lastgroup[1:])])
        out += [body[done:a], ln_marker(clue, name, kind="person")]
        done = b
    return "".join(out) + body[done:]


def clue_of_link(body: str, start: int, end: int, name: str) -> str | None:
    """Who a link's words name, read as the name before a cue is: what stands
    before the link, its ``name``, and the dates and titles up to the cue."""
    lo = max(0, start - _REACH)
    edges = [m.end() for m in _EDGE.finditer(body, lo, start)]
    before = markers_to_text(body[edges[-1] if edges else lo:start])
    said = re.match(r"[^\[\]«»]{0,140}(?=\[)", body[end:])
    for after in ([said[0]] if said else []) + [""]:
        if who := named(before + name + after):
            return who.clue
    return None


def _unmarked(body: str, lo: int, hi: int) -> tuple[str, list[int]]:
    """The text between, its markers out, and where each character stood."""
    chars, at, i = [], [], lo
    for m in [*MARKER_TOKEN_RE.finditer(body, lo, hi), None]:
        end = m.start() if m else hi
        chars.append(body[i:end])
        at += range(i, end)
        i = m.end() if m else hi
    return "".join(chars), at
