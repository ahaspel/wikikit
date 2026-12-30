"""`notes.json`: what a book's editors published about its text later, set as
footnotes at their places; the text itself stays as printed."""
import dataclasses
import json

from fixture_book import BARE
from wikikit import corpora, corrections


def _book(tmp_path, monkeypatch, notes, fixes=None):
    (tmp_path / "notes.json").write_text(json.dumps(notes), encoding="utf-8")
    (tmp_path / "corrections.json").write_text(json.dumps(fixes or {}), encoding="utf-8")
    book = dataclasses.replace(BARE, data_dir=str(tmp_path), data_files=frozenset({"notes.json", "corrections.json"}))
    monkeypatch.setattr(corpora, "current_corpus", lambda: book)
    corrections.reset_cache()


def test_a_note_is_a_footnote_at_its_place_and_setting_it_twice_changes_nothing(tmp_path, monkeypatch):
    _book(tmp_path, monkeypatch, {"1:5": [{"before": "in 1614.", "after": " He", "note": "Errata, 1904: ''read'' 1612"}],
                                  "2:5": [{"before": "in 1614", "after": ".", "note": "another volume's"}]})
    try:
        once = corrections.apply_corrections("master in 1614. He died.", 1)
        assert once == "master in 1614.<ref>Errata, 1904: ''read'' 1612</ref> He died."
        assert corrections.apply_corrections(once, 1) == once
    finally:
        corrections.reset_cache()


def test_notes_are_set_on_the_corrected_text(tmp_path, monkeypatch):
    _book(tmp_path, monkeypatch, {"1:5": [{"before": "at York", "after": ".", "note": "n"}]},
          {"1:5": [{"from": "at Yoik", "to": "at York", "why": "misread"}]})
    try:
        assert corrections.apply_corrections("born at Yoik.", 1) == "born at York<ref>n</ref>."
    finally:
        corrections.reset_cache()


def test_a_book_without_notes_has_none(monkeypatch):
    monkeypatch.setattr(corpora, "current_corpus", lambda: BARE)
    corrections.reset_cache()
    try:
        assert corrections.load_notes() == {}
    finally:
        corrections.reset_cache()
