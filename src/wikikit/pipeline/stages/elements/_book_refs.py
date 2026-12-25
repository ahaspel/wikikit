"""The book's own references and the numbered parts they point to — post-walk.

A book that states its cross-references in a form of its own (Anthon's
"(''Vid.'' Jason, II.)", `Corpus.cited_names`) is read over the WALKED body,
beside the section and figure anchors: a name set in small capitals is an
element of its own, which no single run of text sees after its cue.

``stamp_cited_names`` wraps each name as ``«LN[cite]:name|name«/LN»``, its
number included ("Jason, II"); the export asks `Corpus.cite_index` what it
means.  ``stamp_article_parts`` puts an ``«ANCHOR»`` at each part the book
numbers (`Corpus.article_parts`), a link target and not a heading, so that the
reference lands on "II." and not on the top of the article.
"""
from __future__ import annotations

from wikikit.markers import strip_marker_tokens
from wikikit.pipeline.stages.elements._anchor import anchor_marker
from wikikit.pipeline.stages.elements._link import ln_marker
from wikikit.util.strings import anchor_slug


def stamp_cited_names(body: str) -> str:
    """The names a book cites in its own form, each stamped.  A stamp the book
    then finds no article for strips to its text."""
    from wikikit.corpora import current_corpus
    names = current_corpus().cited_names
    if names is None:
        return body
    out, at = [], 0
    for a, b, *means in names(body):
        name = body[a:b]
        target = means[0] if means else strip_marker_tokens(name, "")
        out += [body[at:a], ln_marker(target, name, kind="cite")]
        at = b
    return "".join(out) + body[at:]


def stamp_article_parts(body: str) -> str:
    """``«ANCHOR»`` at each part the book numbers."""
    from wikikit.corpora import current_corpus
    parts = current_corpus().article_parts
    if parts is None:
        return body
    for at, name in sorted(parts(body), reverse=True):
        body = body[:at] + anchor_marker(anchor_slug(name), name) + body[at:]
    return body
