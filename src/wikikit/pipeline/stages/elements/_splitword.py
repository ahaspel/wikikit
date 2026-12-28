"""Split-word producer — one home for a word broken across a page break.

A transcriber marks both halves of such a word, and Wikisource prints it ONCE.
Which half prints it is the template's own definition, and differs by family:

  * ``{{hws|frag|WORD}}`` / ``{{hwe|frag|WORD}}`` (or both halves named, ``s=``/``e=``)
    — the END prints ``WORD``; the START prints nothing.  So a START may be missing: a transcriber may put it
    in the page's ``<noinclude>`` foot, or put a bare ``igno-`` there instead,
    and the END still carries the word.  Until 2026-12-27 the START was read as
    the printing half, and the word was lost at 691 of the DNB's pages ("after
    Morland, Richard , Rowlandson" for "Richard Wilson") and with it a sentence
    of the Britannica's GLASS.
  * ``{{lps|hws=A|hyph=|hwe=B}}`` / ``{{lpe|…}}`` — the word is two NAMED halves
    (``hws=``/``hwe=``).  ``lps`` prints ``A+B``; ``lpe`` prints nothing.

Reconstruct by recognition, never a preprocess sweep.  One producer reads the
word from whichever encoding the marker uses.
"""
from __future__ import annotations

import re

from wikikit.wikitext import split_top_pipes

# The half that renders nothing: the whole word stands at the other one.
_SILENT_NAMES = frozenset({"hws", "hyphenated word start", "lpe"})
_NAMED_RE = re.compile(r"^\s*([A-Za-z_][\w\-]*)\s*=(.*)$", re.DOTALL)


def _marker_name(raw: str) -> str:
    m = re.match(r"\{\{\s*([^|{}]+?)\s*[|}]", raw)
    return m.group(1).lower() if m else ""


def _split_word_word(raw: str) -> str:
    """The rejoined whole word a split-word marker owns — the second positional slot
    or the `s=`+`e=` halves (hws form), or the `hws=`+`hwe=` halves (lps form).  Shared so `_classify_recurse_slot`
    recurses the SAME word the producer emits."""
    inner = re.sub(r"^\{\{", "", raw)
    inner = re.sub(r"\}\}\s*$", "", inner)
    positional: list[str] = []
    named: dict[str, str] = {}
    for arg in split_top_pipes(inner)[1:]:        # parts[0] is the template name
        m = _NAMED_RE.match(arg)
        if m:
            named[m.group(1).lower()] = m.group(2)
        elif arg != "":
            positional.append(arg)
    if len(positional) > 1:                         # hws form — the word is the second slot
        return positional[1]
    if "s" in named or "e" in named:                # … or its two halves, named
        return named.get("s", "").strip() + named.get("e", "").strip()
    if positional:
        return positional[0]
    return named.get("hws", "") + named.get("hwe", "")  # lps form — join the halves


# `{{hws|frag|WORD}}` / `{{lps|…}}` folded into the peel/recurse/wrap mechanism: the peel
# (`_recurse_slot_content`, the silent half → empty) uses `_split_word_word` + `_marker_name`/`_SILENT_NAMES`,
# the wrap is `_wrap_bare`.  No bespoke producer.
