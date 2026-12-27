"""Each book lists the marks of its cross-references (`Corpus.reference_cues`);
the engine finds them, however they are set, and no others."""
import dataclasses

import pytest

import wikikit.corpora as corpora
from fixture_book import BARE
from wikikit.pipeline.stages.elements._references import stamp_references
from wikikit.xrefs.cues import ReferenceCue, after, before


def _book(monkeypatch, *cues):
    book = dataclasses.replace(BARE, reference_cues=cues)
    monkeypatch.setattr(corpora, "current_corpus", lambda: book)


@pytest.mark.parametrize("text", [
    "Plato (q.v.)", "Plato (q. v.)", "Plato («I»q.v.«/I»)", "Plato («I»q. v«/I».)"])
def test_a_cue_is_found_however_it_is_set(monkeypatch, text):
    _book(monkeypatch, *before("(q.v.)"))
    assert stamp_references(text) == text.replace("Plato", "«LN[w]:Plato|Plato«/LN»")


def test_a_book_may_print_another_bracket(monkeypatch):
    _book(monkeypatch, *before("[q. v.]"))
    assert stamp_references("William Maitland [q. v.], and Plato (q.v.)") == (
        "«LN[w]:William Maitland|William Maitland«/LN» [q. v.], and Plato (q.v.)")


def test_only_the_marks_listed_make_a_reference(monkeypatch):
    text = "see Fabricius; Plato (q.v.)"
    _book(monkeypatch)
    assert stamp_references(text) == text
    _book(monkeypatch, *after("see"))
    assert stamp_references(text) == "see «LN[see]:Fabricius|Fabricius«/LN»; Plato (q.v.)"


def test_the_longer_cue_is_read_first(monkeypatch):
    _book(monkeypatch, *after("see", "see also"))
    assert stamp_references("See also Plato.") == "See also «LN[see_also]:Plato|Plato«/LN»."


@pytest.mark.parametrize("mark, side", [("q.v.", "before"), ("(see)", "before"), ("see", "beside")])
def test_a_cue_it_cannot_read_is_refused(mark, side):
    with pytest.raises(ValueError):
        ReferenceCue(mark, side)
