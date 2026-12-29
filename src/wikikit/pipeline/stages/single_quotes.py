"""Straight single marks set curly (`Corpus.curly_singles`), for a book that
quotes with ‘…’: the DNB, whose transcribers typed 592,000 straight marks and
246,000 curly ones, often in one sentence.

A mark is read by the characters a reader sees beside it, wiki markup looked
through: within or after a word it is an apostrophe or closes a quotation (’,
the same sign), before one it opens (‘).  What that cannot settle is settled by
the word (’tis, the ’45) or by whether a quotation is open.  A prime (81° 5')
is left as it is, and so is markup: runs of two or more, tags, a template's
name, a link's target.

A space the transcriber left inside the marks (‘ Clive ’) is no part of the
book and goes; a ’ typed for the ‘ that opens (’History of New Zealand’) is
turned about when a quotation it could open is closed further on."""
from __future__ import annotations

import re

#: Where a ' is markup, or a name something is looked up by.
_MASK = re.compile(r"<math[^>]*>.*?</math>|<!--.*?-->|<noinclude>.*?</noinclude>|<[^<>\n]*>|\[\[[^\]|\n]*\||\{\{[^|{}\n]*"
                   r"|\[\[(?:file|image|category)[^\]\n]*|\b(?:file|image)\s*=[^|}\n]*|\[https?:\S+|https?://\S+"
                   r"|'{2,}", re.S | re.I)
#: Markup that parts what is on either side of it: an article's bounds, a space.
_BREAK = re.compile(r"<section\b[^<>\n]*>|&(?:nbsp|ensp|emsp|thinsp);", re.I)
_CUT_WORD = re.compile(r"(?:tis|twas|twere|twill|twould|twixt|em|gainst|neath|mongst|tother|prentices?|[sdtn]|ll)\b", re.I)
_YEAR = re.compile(r"(?<!\d)1\d{3}$")
_CUT_YEAR = re.compile(r"\d\d(?!\w)")
_YEAR_ENDS = re.compile(r"\d\d[;,)]")
_BEFORE_A_YEAR = re.compile(r"\b(?:the|of|in|since|and|from)\s+$", re.I)
_DEGREES = re.compile(r"(?:°|\bdeg\.?)\s*\d+(?:\.\d+)?$|\d\s*(?:ft|feet)\s*$")
_SECONDS = re.compile(r"\s*\d+(?:\.\d+)?\s*(?:\"|″|'')")
_OPENS_AFTER = set("([{—–=*#:/“‘\"")
_ENDS = set(".,;:!?)]}—–")
#: What follows a ’ that should be a ‘: words with no mark among them, then a
#: mark that closes (a stop, a space or the end after it).
_CLOSES_AHEAD = re.compile(r"[^‘’'`\n]{3,200}['’](?=[\s.,;:)\]]|\Z)")


def curly_singles(stream: str) -> str:
    if not any(mark in stream for mark in "'‘’`"):
        return stream
    masked = _BREAK.sub(lambda m: ("\n" if m[0][0] == "<" else " ") * len(m[0]), stream)
    masked = _MASK.sub(lambda m: "\0" * len(m[0]), masked)
    out, size = list(stream), len(stream)

    def before(i: int) -> str:
        """The character a reader sees before place i; "" at a line's start,
        and at a template's second value (`{{hwe|cal|'Critical}}`)."""
        i -= 1
        if i > 0 and masked[i] == "|" and masked[i - 1] != "\0":
            return ""
        while i >= 0 and (masked[i] in "\0|" or masked[i] in "[]{}" and masked[i] in (masked[i - 1:i], masked[i + 1:i + 2])):
            i -= 1
        return "" if i < 0 or masked[i] == "\n" else masked[i]

    def after(i: int) -> str:
        i += 1
        while i < size and (masked[i] == "\0" or masked[i] in "[]{}" and masked[i] in (masked[i - 1:i], masked[i + 1:i + 2])):
            i += 1
        return "" if i >= size or masked[i] in "\n|" else masked[i]

    def close_up(space: int, mark: int) -> None:
        """The one space between a mark and the words it encloses, taken out."""
        beyond = 2 * space - mark
        if 0 <= beyond < size and masked[space] == " " and (masked[beyond].isalnum() or beyond < space and masked[beyond] in ".,;:!?)]\"”"):
            out[space] = ""

    is_open = False
    for m in re.finditer(r"['‘’`]|\n\s*\n", masked):
        i, mark = m.start(), m[0]
        if mark[0] == "\n":
            is_open = False
            continue
        if mark == "‘":
            if is_open and before(i).isspace() and after(i).isspace() and not _CLOSES_AHEAD.match(masked, i + 1):
                out[i], is_open = "’", False                      # ‘The Lady of Lyons ‘ by
                close_up(i - 1, i)
                continue
            is_open = True
            close_up(i + 1, i)
            continue
        p, n = before(i), after(i)
        if mark == "`":                                           # typed for a ‘
            if n.isalnum() and not p.isalnum():
                out[i], is_open = "‘", True
            continue
        if mark == "’":
            if p.isspace() and n.isalpha() and not is_open and not _CUT_WORD.match(masked, i + 1) \
                    and _CLOSES_AHEAD.match(masked, i + 1):
                out[i], is_open = "‘", True
                continue
            if is_open and p.isspace() and (n in ("", "(") or n.isspace() or n in _ENDS):
                close_up(i - 1, i)
            is_open = is_open and p.isalpha() and n.isalpha()
            continue
        ahead = masked[i + 1:i + 14]
        bare = p == "" or p.isspace() or p in _OPENS_AFTER
        if p.isdigit() and not n.isalpha():
            if _DEGREES.search(masked[max(0, i - 14):i]) or _SECONDS.match(ahead) \
                    or not is_open and not _YEAR.search(masked[max(0, i - 5):i]):
                continue                                          # minutes, feet
            new = "’"
        elif not bare:                                            # ,'for once speak
            new = "‘" if p in ",.;" and n.isalpha() and not is_open and not _CUT_WORD.match(ahead) else "’"
        elif n == "" or n.isspace() or n in _ENDS and not re.match(r"\.\s?\.", ahead):
            new = "’" if is_open or n in _ENDS or p == '"' else "‘"
        elif n == "(" and p.isspace() and is_open:                # ‘The Knot '(1871)
            new = "’"
        elif _CUT_WORD.match(ahead) or _YEAR_ENDS.match(ahead) or _CUT_YEAR.match(ahead) and _BEFORE_A_YEAR.search(masked[max(0, i - 8):i]):
            out[i] = "’"
            continue
        else:
            new = "‘"
        if new == "‘":
            close_up(i + 1, i)
        elif is_open and p.isspace() and (n in ("", "(") or n.isspace() or n in _ENDS):
            close_up(i - 1, i)
        is_open = new == "‘" or is_open and p.isalpha() and n.isalpha()
        out[i] = new
    return "".join(out)
