"""What a download says of its book is the book's: who transcribed it, whether
it has a DOI, and the line that says it is not yet proofread."""
import dataclasses

import pytest

from fixture_book import BARE
from wikikit import corpora
from wikikit.corpora import Transcriber
from wikikit.epub.fts import fold
from wikikit.export import tei

OURS = Transcriber("transcription", "fixture.example", "Read from its scans by {host}.")
ARTICLE = {"stable_id": "01-0001-abc", "title": "Leda", "volume": 1, "page_start": "1", "page_end": "1",
           "body": "a daughter of Thestius.", "source_quality": {"lowest_level": 3, "transcribed_pages": [1]}}


@pytest.fixture
def book(monkeypatch):
    def use(**facts):
        made = dataclasses.replace(BARE, **facts)
        monkeypatch.setattr(corpora, "_BOOK", made)
        monkeypatch.setattr(corpora, "_BOOK_PATH", [corpora.settings.corpus])
        return made
    return use


def test_the_credit_is_the_books_own(book):
    book(transcriber=OURS)
    assert tei.transcriber_credit() == ('<respStmt xml:id="transcription"><resp>transcription</resp>'
                                        "<orgName>fixture.example</orgName></respStmt>")


def test_no_doi_before_the_deposit(book):
    book()
    assert tei.doi_idno() == ""
    book(concept_doi="10.5281/zenodo.1")
    assert "zenodo.1" in tei.doi_idno()


@pytest.mark.parametrize("says", [True, False])
def test_a_book_may_leave_out_the_proofreading_line(book, monkeypatch, says):
    made = book(transcription_notice=says, transcriber=OURS)
    monkeypatch.setattr(type(made), "template", lambda self, name, **values: "<sourceDesc/>")
    assert ("not yet been proofread" in tei._header(ARTICLE)) is says


def test_a_ligature_is_found_by_its_letters():
    assert fold("Ægyptus") == fold("Aegyptus") == "aegyptus" and fold("Œnone") == "oenone"


def test_starred_and_long_page_numbers_do_not_disorder_the_book():
    """Page numbers that are text ("1032", "89*") are ordered by the scan."""
    from wikikit.export.article_json import book_order
    rows = [{"title": t, "volume": 1, "page_start": p, "page_end": p, "ws_page_start": leaf, "ws_page_end": leaf}
            for t, p, leaf in (("Philippus", "1032", 1050), ("Alpha", "89*", 99), ("Abantis", "9", 19), ("Abæ", "9", 19))]
    assert [r["title"] for r in sorted(rows, key=lambda r: book_order(r, r["title"]))] \
        == ["Abæ", "Abantis", "Alpha", "Philippus"]


def test_a_gap_inside_a_signature():
    from wikikit.site.prose import render
    assert render("::New York ::April 16.", lambda n, p: None).html \
        == "<p>&emsp;&emsp;&emsp;&emsp;New York&emsp;April 16.</p>"


def test_list_items_are_parted_for_a_readers_own_search():
    # Thorium searches a page's raw text: PINDARPLATOPLUTARCH, before this
    import re
    from wikikit.epub.build import xhtml_doc
    page = xhtml_doc("Greek", "<h1>Greek</h1><ul><li><a>PINDAR</a></li><li><a>PLATO</a></li></ul><p>a <i>b</i>c</p>")
    text = re.sub(r"<[^>]+>", "", page.split("<body>")[1])
    assert text.split() == ["Greek", "PINDAR", "PLATO", "a", "bc"]
