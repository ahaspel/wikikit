"""Paragraphs a book runs on, a long dash between them (`Corpus.dash_paragraphs`).

Anthon sets an article as one block and marks each change of subject with a dash
after the full stop: "…fell under the Roman power.—It is commonly believed…".
The same dash stands between his citations, and in the middle of a sentence.
Told apart by where it stands: a paragraph's dash follows a finished sentence,
outside brackets and italics, and what comes after it is not a citation.

A matter of display: the text keeps its dash, and the page breaks there.
"""
import re

from wikikit.markers import collapse_links, strip_marker_tokens

_MARK = re.compile(r"«(/?)([A-Z]+)[^«»]*»")
_DASH = re.compile(r"\s*—+\s*")
_ENDS = re.compile(r"[.?!][)\]”’\"]*$|[)\]][”’]?$")
_BEGINS = re.compile(r"[“‘\"(\[]*(?:[^\W\d_a-zß-öø-ÿ]|\d+\.)")
_ITALIC = re.compile(r"«I».*?«/I»", re.S)
_WORD = re.compile(r"\b[a-z]{4,}\b")


def _inside(text: str) -> list[tuple[int, int]]:
    """Stretches a paragraph cannot begin in: between brackets that match, and
    between a marker and its close.  A bracket whose partner is worn away
    encloses nothing."""
    spans, brackets, marks = [], [], []
    for m in re.finditer(r"[()\[\]]|" + _MARK.pattern, text):
        c = m.group()
        if c in "([":
            brackets.append(m.start())
        elif c in ")]":
            if brackets:
                spans.append((brackets.pop(), m.end()))
        elif m.group(1):
            name = m.group(2)
            for i in range(len(marks) - 1, -1, -1):
                if marks[i][0] == name:
                    spans.append((marks[i][1], m.end()))
                    del marks[i:]
                    break
        else:
            marks.append((m.group(2), m.start()))
    return spans


def _plain(text: str) -> str:
    return strip_marker_tokens(collapse_links(text), "")


def _citation(segment: str) -> bool:
    """A work and its place, "Theocrit., Idyll., 25", or the rest of a bracket
    whose opening has worn away."""
    close, opened = segment.find(")"), segment.find("(")
    if 0 <= close < 100 and (opened < 0 or close < opened) and not _WORD.search(
            _plain(_ITALIC.sub("", segment[:close]))):
        return True
    words = _plain(_ITALIC.sub("", segment))
    return len(words) < 60 and "«I»" in segment[:40] and not _WORD.search(words)


def break_at_dashes(body: str) -> str:
    dashes = list(_DASH.finditer(body))
    if not dashes:
        return body
    spans = _inside(body)
    # The outer stretches alone, in order, so each dash is asked once.
    outer: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if not outer or start >= outer[-1][1]:
            outer.append((start, end))
    open_dashes, k = [], 0
    for m in dashes:
        while k < len(outer) and outer[k][1] <= m.start():
            k += 1
        if k == len(outer) or m.start() < outer[k][0]:
            open_dashes.append(m)
    out, last = [], 0
    for i, m in enumerate(open_dashes):
        after = open_dashes[i + 1].start() if i + 1 < len(open_dashes) else len(body)
        segment = body[m.end():after].split("«P»")[0]
        if (_ENDS.search(_plain(body[max(0, m.start() - 80):m.start()]).rstrip())
                and _BEGINS.match(_plain(segment).lstrip())
                and not _citation(segment)):
            out += [body[last:m.start()], "«P»"]
            last = m.end()
    return "".join(out) + body[last:]
