"""A book's own form of cross-reference (`Corpus.cited_names` / `cite_index`)
and the numbered parts it points to: stamped where the book finds them, and in
no other book."""
import dataclasses

import pytest

import wikikit.corpora as corpora
import wikikit.pipeline.stages.elements as E
from fixture_book import BARE
from wikikit.export.sections import detect_sections
from wikikit.link_resolver import LinkResolver
from wikikit.pipeline.stages.elements._book_refs import stamp_article_parts, stamp_cited_names
from wikikit.xrefs.extractor import extract_xrefs


def _reading(monkeypatch, **hooks):
    book = dataclasses.replace(BARE, **hooks)
    monkeypatch.setattr(corpora, "current_corpus", lambda: book)


def test_the_names_the_book_finds_are_stamped(monkeypatch):
    _reading(monkeypatch, cited_names=lambda t: [(5, 9)], cite_index=lambda rows: None)
    out = stamp_cited_names("Vid. Leda.")
    assert out == "Vid. «LN[cite]:Leda|Leda«/LN»."
    (ref,) = extract_xrefs(out)
    assert ref["xref_type"] == "cite" and ref["display"] == "Leda"


def test_a_name_in_small_capitals_keeps_them(monkeypatch):
    _reading(monkeypatch, cited_names=lambda t: [(5, 22)], cite_index=lambda rows: None)
    assert (stamp_cited_names("Vid. «SC»Leda«/SC», II.).")
            == "Vid. «LN[cite]:Leda, II|«SC»Leda«/SC», II«/LN».).")


def test_what_the_words_mean_can_differ_from_the_words(monkeypatch):
    _reading(monkeypatch, cited_names=lambda t: [(5, 15, "Supplement, II")], cite_index=lambda rows: None)
    out = stamp_cited_names("Vid. Supplement.")
    assert out == "Vid. «LN[cite]:Supplement, II|Supplement«/LN»."
    assert extract_xrefs(out)[0]["display"] == "Supplement, II"


def test_a_book_without_the_hooks_is_untouched(monkeypatch):
    monkeypatch.setattr(corpora, "current_corpus", lambda: BARE)
    assert stamp_cited_names("Vid. Leda.") == "Vid. Leda."
    assert stamp_article_parts("—II. A king") == "—II. A king"
    assert "«LN[see]" in E._stamp_see_windows("see Leda and")


def test_its_see_and_compare_are_then_prose(monkeypatch):
    _reading(monkeypatch, cited_names=lambda t: [], cite_index=lambda rows: None)
    assert E._stamp_see_windows("see Fabricius and") == "see Fabricius and"


def test_a_numbered_part_is_a_target_and_not_a_heading(monkeypatch):
    _reading(monkeypatch, article_parts=lambda b: [(1, "II"), (13, "III")])
    body = stamp_article_parts("—II. A king.—III. A town.")
    assert body == "—«ANCHOR:ii|II»II. A king.—«ANCHOR:iii|III»III. A town."
    assert [(s["title"], s["id"], s["kind"]) for s in detect_sections(body)] == [
        ("II", "section-ii", "anchor"), ("III", "section-iii", "anchor")]


def test_a_reference_lands_on_the_part_it_names():
    r = LinkResolver.__new__(LinkResolver)
    r.cited = {"Jason, II": ("a", "II"), "Jason, IX": ("a", "IX"), "Leda": "b"}.get
    r.cited = lambda name, self_fn, found=r.cited: found(name)
    r._sec_cache = {"a": [{"title": "II", "slug": "ii"}], "b": []}
    assert r.resolve_cited("Jason, II", "b") == ("a", "ii")
    assert r.resolve_cited("Jason, II", "a") == ("a", "ii")        # a part of this article
    assert r.resolve_cited("Jason, IX", "b") == ("a", None)        # no such part: the article
    assert r.resolve_cited("Jason, IX", "a") == (None, None)
    assert r.resolve_cited("Leda", "b") == (None, None) == r.resolve_cited("Boeckh", "a")


def test_the_two_hooks_go_together():
    with pytest.raises(ValueError):
        dataclasses.replace(BARE, cited_names=lambda t: [])
