"""An editor's own prose (a book's docs/about.txt) as HTML, in the markup
Britannica's introduction is written in:

    a blank line            a new paragraph
    THEMISTOCLES            a word in capitals: linked to that article, if there is one
    {{Virgil|VIRGILIUS}}    these words, linked to that article; {{Plato}} alone, by its own name
    [words](address)        a link anywhere else
    *italic*
    ---The plates.---       a heading in the margin, listed at the top of the page
    :New York ::April 16    a line set in, `::` twice as far; `::` inside it, a gap
    # ...                   a line for the writer, not shown
"""
from __future__ import annotations

import html
import re
from collections.abc import Callable
from typing import NamedTuple

from wikikit.util.strings import section_slug


class Prose(NamedTuple):
    html: str
    headings: list[tuple[str, str]]         # (anchor, heading), in order
    links: list[tuple[str, str]]            # (the name written, the article's title)
    unlinked: list[str]                     # {{...}} naming no article


_CAPS = re.compile(r"(?<![\w&])[A-ZÆŒ][A-ZÆŒ'’-]+(?:\s[A-ZÆŒ][A-ZÆŒ'’.-]*)*(?!\w)")


def render(text: str, article: Callable[[str, str], tuple[str, str] | None],
           plain: frozenset[str] = frozenset()) -> Prose:
    """`article(name, paragraph)` -> (address, title), or None to leave the
    name unlinked; `plain`: capitals that are never an article (the writer's
    own name)."""
    headings, links, unlinked, out = [], [], [], []
    lines = [l for l in text.splitlines() if not l.startswith("#")]
    for block in re.split(r"\n(?:[ \t]*\n)+", "\n".join(lines).strip()):
        if not block.strip():
            continue
        held: list[str] = []

        def hold(made: str) -> str:
            held.append(made)
            return f"\x02{len(held) - 1}\x02"

        def named(m: re.Match) -> str:
            shown, _, name = m[1].partition("|")
            hit = article((name or shown).strip(), block)
            if not hit:
                unlinked.append((name or shown).strip())
                return shown
            links.append(((name or shown).strip(), hit[1]))
            return hold(f'<a href="{hit[0]}">{html.escape(shown, quote=False)}</a>')

        def caps(m: re.Match) -> str:
            name = m[0].rstrip(".")
            hit = None if name in plain else article(name, block)
            if not hit:
                return m[0]
            links.append((name, hit[1]))
            return hold(f'<a href="{hit[0]}">{html.escape(name, quote=False)}</a>') + m[0][len(name):]

        def heading(m: re.Match) -> str:
            words = m[1].strip()
            headings.append((section_slug(words), words))
            return hold(f'<span class="shoulder-heading" id="{headings[-1][0]}">{html.escape(words, quote=False)}</span>')

        t = re.sub(r"-{3}(.+?)-{3}", heading, block)
        t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)",
                   lambda m: hold(f'<a href="{html.escape(m[2])}">{html.escape(m[1], quote=False)}</a>'), t)
        t = re.sub(r"\{\{([^}]+)\}\}", named, t)
        t = html.escape(_CAPS.sub(caps, t), quote=False)
        t = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", t)
        t = "<br>".join(re.sub(r"^:+", lambda m: "&emsp;" * 2 * len(m[0]), re.sub(r"(?<=\S)\s*::\s*", "&emsp;", l)) for l in t.split("\n")) \
            if re.search(r"^:", t, re.M) else " ".join(l.strip() for l in t.split("\n"))
        while "\x02" in t:
            t = re.sub(r"\x02(\d+)\x02", lambda m: held[int(m[1])], t)
        out.append(f"<p>{t}</p>")
    return Prose("\n".join(out), headings, links, unlinked)
