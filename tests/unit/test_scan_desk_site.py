"""wikikit.scan.desk_site: one desk page for every book, and whose pages it shows."""
import json

import pytest

from wikikit.scan import desk_site, supplied
from wikikit.scan.desk_site import DeskBook


def _book(tmp_path, **more) -> DeskBook:
    css = tmp_path / "desk.css"
    css.write_text(":root { --text: serif; }\n", encoding="utf-8")
    return DeskBook(name="Anthon", repo="someone/a-book", label=lambda v, p: f"p. {p}", scan=lambda v, p: None,
                    css=css, starts={1: 3}, **more)


@pytest.fixture
def pages(tmp_path, monkeypatch):
    """Supplied pages of volume 1 by leaf: (owner given, level); each fetched by "me"."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(supplied, "path_for", lambda v, p: tmp_path / f"vol_{v:02d}" / f"vol{v:02d}-page{p:04d}.json")
    monkeypatch.setattr(supplied, "level", lambda payload: payload["level"])

    def write(payload):
        f = supplied.path_for(payload["volume"], payload["page_number"])
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(supplied, "write", write)
    monkeypatch.setattr(supplied, "read", lambda v, p: json.loads(supplied.path_for(v, p).read_text(encoding="utf-8")))
    for leaf, level in {2: 1, 3: 1, 4: 3, 5: 0, 6: 2, 7: 1}.items():
        write({"volume": 1, "page_number": leaf, "level": level, "provenance": {"fetched_by": "me"}})
    (tmp_path / "desk").mkdir()
    (tmp_path / "desk" / "people.json").write_text('{"me": "contrib/me", "you": "contrib/you"}', encoding="utf-8")


def test_the_page_has_every_slot_filled(tmp_path):
    page = desk_site.desk_page(_book(tmp_path, help="<p>Its own help.</p>\n"))
    assert "@@" not in page
    assert "<title>Anthon Proofreading Desk</title>" in page
    assert '"anthon-desk-token"' in page and "--text: serif" in page and "Its own help." in page


def test_only_a_book_of_several_volumes_is_told_where_to_start(tmp_path):
    assert "<b>Start from.</b>" not in desk_site.desk_page(_book(tmp_path))
    assert "<b>Start from.</b>" in desk_site.desk_page(_book(tmp_path, several_volumes=True))


def test_waiting_leaves_out_front_matter_blank_leaves_and_what_is_proofread(tmp_path, pages):
    assert desk_site.waiting(_book(tmp_path), "me") == [(1, 3), (1, 6), (1, 7)]


def test_reserved_pages_stay_off_the_trusted_desk(tmp_path, pages):
    (tmp_path / "desk/volunteers.json").write_text('{"pages":["1:3","1:7-8"]}', encoding="utf-8")
    assert desk_site.waiting(_book(tmp_path), "me") == [(1, 6)]


def test_pages_given_away_wait_for_the_one_they_are_given_to(tmp_path, pages, capsys):
    desk_site.give("you", desk_site.named_pages(["1:3-4", "1:6", "1:99"]))
    book = _book(tmp_path)
    assert desk_site.waiting(book, "you") == [(1, 3), (1, 6)]
    assert desk_site.waiting(book, "me") == [(1, 7)]
    said = capsys.readouterr().out
    assert "2 page(s) given to you" in said
    assert "proofread already, left alone: 1:4" in said and "not transcribed, left alone: 1:99" in said


def test_a_page_given_back_to_who_fetched_it_names_no_other_owner(pages):
    desk_site.give("you", {(1, 3)})
    desk_site.give("me", {(1, 3)})
    assert supplied.read(1, 3)["provenance"] == {"fetched_by": "me"}


def test_no_page_is_given_to_someone_without_a_desk(pages):
    with pytest.raises(SystemExit, match="has no desk"):
        desk_site.give("nobody", {(1, 3)})
