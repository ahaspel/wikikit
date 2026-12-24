"""A book whose titles are not bold says where they end (`Corpus.title_end`),
and they keep the case they are written in; other books are read as before."""
import dataclasses

import pytest

import wikikit.pipeline.stages.elements._title as T
from fixture_book import BARE

OPENING = "{{sc|Craterus}}, I. a general of Alexander, called '''the bold'''"


@pytest.fixture
def book(monkeypatch):
    def use(corpus):
        monkeypatch.setattr(T, "current_corpus", lambda: corpus)
    return use


def test_the_book_says_where_its_title_ends(book):
    book(dataclasses.replace(BARE, title_end=lambda opening: opening.index(",")))
    body, span = T.produce_title(OPENING)
    assert span == "{{sc|Craterus}}" and body.startswith("I. a general")


def test_an_opening_without_a_title_has_none(book):
    book(dataclasses.replace(BARE, title_end=lambda opening: None))
    assert T.produce_title("«B»AARDVARK,«/B» an animal")[1] == ""


def test_with_no_hook_small_capitals_open_no_title(book):
    book(BARE)
    assert T.produce_title(OPENING) == (OPENING, "")


def test_small_capitals_are_capitals_unless_the_book_s_titles_are_set_in_them():
    assert T.decode_title("«SC»Craterus«/SC»") == "CRATERUS"
    assert T.decode_title("«SC»Craterus«/SC»", small_caps_as_written=True) == "Craterus"


def test_a_title_over_several_centred_lines_is_one_line():
    assert T.decode_title("«CTR»AN«/CTR»«P»«CTR»ESSAY«/CTR»") == "AN ESSAY"
