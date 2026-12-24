"""The engine's pages offer a reader only what the book has (`@@if name@@`)."""
import dataclasses

import pytest

import wikikit.site.build as B
from fixture_book import BARE

TEXT = "a@@if volumes@@ vol@@end@@@@if one_volume@@ letter@@end@@@@if contributors@@ by@@end@@ z"


@pytest.mark.parametrize("pages, bind, want", [
    ({1: 10}, None, "a letter z"),
    ({1: 10, 2: 10}, lambda s, p: True, "a vol by z"),
])
def test_a_part_is_kept_for_a_book_that_has_the_thing(monkeypatch, pages, bind, want):
    book = dataclasses.replace(BARE, pages=pages, bind_contributors=bind)
    monkeypatch.setattr(B, "current_corpus", lambda: book)
    assert B.fill(TEXT, "t") == want


def test_a_condition_it_does_not_know_and_one_left_open_are_errors():
    with pytest.raises(KeyError):
        B.fill("@@if maps@@x@@end@@", "t")
    with pytest.raises((ValueError, KeyError)):
        B.fill("@@if volumes@@x", "t")
