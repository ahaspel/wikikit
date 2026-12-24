"""A book's own form of cross-reference (`Corpus.cited_names` / `cite_index`):
stamped where the book finds it, and in no other book."""
import dataclasses

import pytest

import wikikit.corpora as corpora
import wikikit.pipeline.stages.elements as E
from fixture_book import BARE
from wikikit.xrefs.extractor import extract_xrefs


def test_the_names_the_book_finds_are_stamped(monkeypatch):
    book = dataclasses.replace(BARE, cited_names=lambda t: [(5, 9)], cite_index=lambda rows: None)
    monkeypatch.setattr(corpora, "current_corpus", lambda: book)
    out = E._stamp_cited_names("Vid. Leda.")
    assert out == "Vid. «LN[cite]:Leda|Leda«/LN»."
    (ref,) = extract_xrefs(out)
    assert ref["xref_type"] == "cite" and ref["display"] == "Leda"


def test_a_book_without_the_hook_is_untouched(monkeypatch):
    monkeypatch.setattr(corpora, "current_corpus", lambda: BARE)
    assert E._stamp_cited_names("Vid. Leda.") == "Vid. Leda."


def test_the_two_hooks_go_together():
    with pytest.raises(ValueError):
        dataclasses.replace(BARE, cited_names=lambda t: [])
