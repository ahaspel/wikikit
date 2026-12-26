"""Phase 5.4: resolve inline xrefs POST-EXPORT.

With ``defer_xrefs`` the export writes each article's body with its raw producer
markers (``«LN:target|display»`` / ``«EB9»``) and no ``rendered_html``.  This
phase does the REORDER: it runs the SAME decoration + render the export used to
do inline — ``_xrefs_from_body`` → ``xref_panel_entries`` → ``_link_xrefs_in_body``
→ ``render_article`` — but NOW, after the topic resolution + kind index + the
classified TOC exist.  Resolution routes through the shared ``LinkResolver``
(fill + prose-fish; the see tier filters on the source article's TOC topics) —
docs/xref_resolution_strategy.md, [[project_resolver_consolidation]].

Sole (re)writer of `xref_resolution.jsonl`; patches each article JSON in place
(body, word_count, xrefs panel, rendered_html).
"""
from wikikit import known_as
from wikikit.corpora import current_corpus
import json
import sys
from pathlib import Path

from wikikit.db.models import Article
from wikikit.db.session import SessionLocal
from wikikit.export.article_json import (
    _link_xrefs_in_body, _safe_filename, _xrefs_from_body,
    build_title_index, panel_xrefs, register_stable_id_dedup, xref_panel_entries,
)
from wikikit.link_resolver import LinkResolver
from wikikit.markers import countable_words
from wikikit.render.article import render_article

ART = current_corpus().derived("articles")
_SKIP = {"index.json", "contributors.json"}


class Resolution:
    """What resolving an article's xrefs reads, built once over the whole
    corpus: the ONE name→article resolver, its picks' DB ids, and the export's
    title index.  The build's pass and the desk's one page share it.  The
    caller must have replayed ``register_stable_id_dedup`` first."""

    def __init__(self, session):
        from wikikit.export.article_json import article_sort_key
        self.session = session
        all_articles = sorted(session.query(Article).all(), key=article_sort_key)
        # The ONE name→article resolver (reads the exported index.json — same
        # filename space as _safe_filename post-dedup); fn_to_id maps its picks
        # back to DB ids for the resolved Xref values.
        self.resolver = LinkResolver(aliases=True)
        self.fn_to_id = {_safe_filename(a, a.title): a.id for a in all_articles
                         if a.article_type != "plate"}
        # The export's own builder, not a mirror of it: the mirror kept plates and
        # skipped article_sort_key, so the two indexes disagreed about which article
        # owns a title.
        self.g2f = build_title_index(all_articles)

    def link(self, body: str, article_id: int, stable_id: str) -> tuple[str, list]:
        """One article's body with its xrefs resolved and baked → (body, panel
        entries).  A reference that resolves to nothing is left as its text."""
        xrefs = _xrefs_from_body(body, article_id, self.resolver,
                                 fn_to_id=self.fn_to_id, self_fn=stable_id + ".json")
        xref_list = xref_panel_entries(xrefs, self.session)
        return _link_xrefs_in_body(body, xrefs, stable_id, self.session, self.g2f), xref_list


def resolve_and_render(session, payloads: dict, decorate=None) -> int:
    """Resolve every article's xrefs, bake the links, render — IN MEMORY.

    The phase as a transform over the loaded corpus (the caller owns load/write),
    so the merged post-export pass applies it without its own corpus round-trip.
    Writes ``xref_resolution.jsonl`` (it is the sole writer of that snapshot).
    Returns the number of articles processed.

    ``decorate(body, payload)`` (optional) is applied to the FINAL baked body
    just before the render; the payload rides along so a decoration can key
    on ARTICLE facts (the table wide-hints skip plates — a plate's tables
    are layout, not content).  Body decorations keyed on body content (the
    wide-hints hash each table span) MUST see the post-resolution form —
    annotating before the «LN» targets bake changes the span bytes and every
    cache lookup silently misses (the 13-article wide-hint gap found
    adjudicating the 2026-07-24 rebuild).

    NOTE the caller must have replayed ``register_stable_id_dedup`` before any
    ``_safe_filename`` call — otherwise a BOG/BOGÓ-type pair drops its -N suffix
    and bakes a dangling ``resolved_to``.
    """
    resolution = Resolution(session)
    xref_rows: list = []
    n = 0
    for d in payloads.values():
        article = session.get(Article, d["id"])
        if article is None:
            continue
        src = d["stable_id"]
        body, xref_list = resolution.link(d["body"], article.id, src)
        for e in xref_list:
            xref_rows.append({
                "source": src, "surface": e["surface_text"],
                "target": e["normalized_target"], "type": e["xref_type"],
                "status": e["status"], "resolved_to": e.get("target_filename"),
                **({"section": e["target_section"]}
                   if e.get("target_section") else {}),
            })
        if decorate is not None:
            body = decorate(body, d)
        d["body"] = body
        # The body was just rewritten, so the count is recomputed — by the ONE
        # function that owns it.  This line was `len(body.split())` and ran
        # after the export's `countable_words`, so it silently replaced the
        # fixed count with the marker-stream count on every article: the
        # 2026-09-26 rebuild shipped 37,225 counts identical to the pre-fix
        # ones.  `check_word_counts.py` gates the shipped field now.
        d["word_count"] = countable_words(body)
        d["xrefs"] = panel_xrefs(xref_list, src + ".json")
        companion = resolution.resolver.companions.get(src + ".json")
        if companion:
            d["companion"] = dict(zip(("words", "filename"), companion))
        d["rendered_html"] = render_article(d, target="site")
        n += 1
        if n % 5000 == 0:
            print(f"  [xrefs] resolved + rendered {n} articles…", flush=True)

    named = known_as.attach(payloads.values(), known_as.known_names(current_corpus()))
    if named:
        print(f"  [names] {named} names readers know articles by")

    # ONE-SHOT guard: on a deferred export the corpus yields tens of
    # thousands of references; zero across the whole corpus means the bodies
    # are ALREADY BAKED (targets are filename-shaped and fail extraction) and
    # a write now would strip every window display corpus-wide — exactly the
    # 2026-07-24 re-run damage.  Refuse loudly instead.
    if n > 1000 and not xref_rows:
        raise RuntimeError(
            "resolve_and_render extracted ZERO xrefs from a full corpus — the "
            "bodies look already baked.  post_export is ONE-SHOT: re-run "
            "Phase 4 (corpus-export) first.")
    dump = ART.parent / "xref_resolution.jsonl"
    with dump.open("w", encoding="utf-8") as fh:
        for row in xref_rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"Resolved xrefs for {n} articles; {len(xref_rows)} xrefs → {dump}")
    return n


def main() -> None:
    """Standalone: load the corpus, resolve + render, write back."""
    from wikikit.export.corpus import load_corpus, write_corpus
    session = SessionLocal()
    try:
        register_stable_id_dedup(session.query(Article).all())
        payloads, _ = load_corpus(ART)
        resolve_and_render(session, payloads)
        write_corpus(payloads)
    finally:
        session.close()


if __name__ == "__main__":
    main()
