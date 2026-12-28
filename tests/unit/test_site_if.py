"""The engine's pages offer a reader only what the book has (`@@if name@@`)."""
import dataclasses

import pytest

import wikikit.site.build as B
from fixture_book import BARE

TEXT = "a@@if volumes@@ vol@@end@@@@if letters@@ letter@@end@@@@if contributors@@ by@@end@@ z"


@pytest.mark.parametrize("pages, bind, want", [
    ({1: 10}, None, "a letter z"),
    ({1: 10, 2: 10}, lambda s, p: True, "a vol by z"),
])
def test_a_part_is_kept_for_a_book_that_has_the_thing(monkeypatch, pages, bind, want):
    book = dataclasses.replace(BARE, pages=pages, bind_contributors=bind)
    monkeypatch.setattr(B, "current_corpus", lambda: book)
    assert B.fill(TEXT, "t") == want


def test_one_alphabet_over_many_volumes_offers_both_letters_and_volumes(monkeypatch):
    book = dataclasses.replace(BARE, pages={1: 10, 2: 10}, one_alphabet=True)
    monkeypatch.setattr(B, "current_corpus", lambda: book)
    assert B.fill(TEXT, "t") == "a vol letter z"


def test_a_condition_it_does_not_know_and_one_left_open_are_errors():
    with pytest.raises(KeyError):
        B.fill("@@if maps@@x@@end@@", "t")
    with pytest.raises((ValueError, KeyError)):
        B.fill("@@if volumes@@x", "t")


def test_a_book_with_a_face_of_its_own_gets_it_and_not_the_engines(monkeypatch, tmp_path):
    text = "@@if engine_face@@didot @@end@@@@if own_face@@linked @@end@@@@text_face|css@@"
    book = dataclasses.replace(BARE, site_dir="site")
    monkeypatch.setattr(B, "current_corpus", lambda: book)
    monkeypatch.setattr(B, "book_root", lambda: tmp_path)
    (tmp_path / "site").mkdir()
    assert B.fill(text, "t") == 'didot "Greek Didot", Georgia'
    book = dataclasses.replace(book, text_face='"Gentium Plus", Georgia')
    (tmp_path / "site" / B.FACE).write_text("", encoding="utf-8")
    assert B.fill(text, "t") == 'linked "Gentium Plus", Georgia'


def test_a_books_own_page_gets_the_library_line_where_it_asks(tmp_path):
    page = tmp_path / "home.html"
    page.write_text(f"<body>{B.IMPRINT_MARK}</body>", encoding="utf-8")
    assert B._bytes(page).decode() == f"<body>{B.IMPRINT}</body>"
    script = tmp_path / "x.js"
    script.write_text(B.IMPRINT_MARK, encoding="utf-8")
    assert B._bytes(script).decode() == B.IMPRINT_MARK


def test_downloads_and_scans_are_offered_only_where_there_are_some(monkeypatch, tmp_path):
    text = "@@if downloads@@get @@end@@@@if no_scans@@hidden @@end@@@@monogram@@"
    monkeypatch.setattr(B, "current_corpus", lambda: dataclasses.replace(BARE, site_dir="site", monogram="DNB"))
    monkeypatch.setattr(B, "book_root", lambda: tmp_path)
    (tmp_path / "site").mkdir()
    assert B.fill(text, "t") == "hidden DNB"
    (tmp_path / "site" / "download.html").write_text("", encoding="utf-8")
    (tmp_path / B.current_corpus().derived("scans")).mkdir(parents=True)
    monkeypatch.setattr(B, "current_corpus", lambda: dataclasses.replace(BARE, site_dir="site", monogram="EB"))
    assert B.fill(text, "t") == "get EB"


def test_three_letters_go_down_the_badge_and_two_across_it():
    assert B.monogram_mark("DNB").count("<text ") == 3
    assert ">EB</text>" in B.monogram_mark("EB") and 'font-size="16"' in B.monogram_mark("EB")


def test_every_page_of_a_book_has_the_one_head(monkeypatch):
    monkeypatch.setattr(B, "current_corpus", lambda: dataclasses.replace(
        BARE, work_name="A Dictionary", edition_label="Second Edition", monogram="A"))
    head = B.masthead()
    assert "A Dictionary, Second Edition</span></a></h1>" in head and "/home.html" in head
    assert B.fill("@@masthead@@", "t") == head
    own = B.page_head("Preface", [("Articles", "/index.html"), ("Download", "/download.html")])
    assert head in own and ">Preface</h2>" in own and own.index("/download.html") < own.index("Preface")
    for page in ("index", "contributors", "viewer", "scans"):
        assert (B.PAGES / f"{page}.html").read_text(encoding="utf-8").count("@@masthead@@") == 1
    # the engine's own page name is set as a book's is
    assert B.PAGE_NAME.format("Articles") in (B.PAGES / "index.html").read_text(encoding="utf-8")
