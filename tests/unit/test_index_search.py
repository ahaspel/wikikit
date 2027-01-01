"""The search loader (`wikikit.site.index_search`), read as the plain file it is
shipped as."""
import importlib.util
from pathlib import Path

import pytest

import wikikit.site

FILE = Path(wikikit.site.__file__).with_name("index_search.py")


def load():
    spec = importlib.util.spec_from_file_location("index_search", FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_ligature_is_spelled_out_beside_the_text(monkeypatch):
    monkeypatch.setenv("MEILI_MASTER_KEY", "x")
    monkeypatch.setenv("MEILI_INDEX", "x")
    plain = load().plain_spellings
    assert plain("Æneas, son of Venus; Æneas and Œdipus, Cæsar") == "Aeneas Caesar Oedipus"
    assert plain("Leda") == ""


@pytest.mark.parametrize("missing", ["MEILI_MASTER_KEY", "MEILI_INDEX"])
def test_it_never_guesses_a_key_or_an_index(monkeypatch, missing):
    monkeypatch.setenv("MEILI_MASTER_KEY", "x")
    monkeypatch.setenv("MEILI_INDEX", "x")
    monkeypatch.delenv(missing)
    with pytest.raises(SystemExit):
        load()


def test_the_notes_are_indexed_under_the_numbers_the_page_gives_them(monkeypatch):
    monkeypatch.setenv("MEILI_MASTER_KEY", "x")
    monkeypatch.setenv("MEILI_INDEX", "x")
    from wikikit.render.article import notes_list
    notes_of = load().notes_of
    item = '<li id="fn-{0}" value="{0}"><a onclick="x" href="#">{0}.</a> {1}</li>'
    page = "<p>Text.</p>" + notes_list(item.format(1, "<i>for</i> 1648 &amp; <i>read</i> 1649")
                                       + item.format(2, "<ul><li>One</li><li>two</li></ul>"))
    assert notes_of({"id": 1, "rendered_html": page}) == ["for 1648 & read 1649", "One two"]
    assert notes_of({"id": 1, "rendered_html": "<p>Text.</p>"}) == []
    with pytest.raises(SystemExit):
        notes_of({"id": 1, "rendered_html": notes_list(item.format(2, "a"))})
