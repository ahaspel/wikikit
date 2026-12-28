"""An article read together from two places in its book (`also_printed`), and
the address left behind."""
from wikikit.render.article import render_article
from wikikit.site.build import PAGES

ARTICLE = {"id": 1, "stable_id": "01-0010-aaaaaa", "title": "Abas", "volume": 1, "page_start": "10",
           "page_end": "10", "word_count": 3, "body": "«TITLE:Abas«/TITLE»a king.«P»", "page_keys": [],
           "sections": [], "xrefs": [], "plates": [], "contributors": []}


def test_the_heading_cites_both_places():
    html = render_article(ARTICLE | {"also_printed": [
        {"words": "Supplement", "pages": ["1409", "1410"], "leaf_start": 7, "leaf_end": 8}]}, target="site")
    assert 'data-page="1409"' in html and "Supplement, pp. 1409" in html
    assert "Supplement" not in render_article(ARTICLE, target="site")


def test_the_viewer_follows_an_address_that_moved():
    page = (PAGES / "viewer.html").read_text(encoding="utf-8")
    assert "article.moved_to" in page and "also_printed" in page


def test_the_first_page_stands_under_a_heading_when_it_says_where():
    from wikikit.render.page_markers import marker_positions
    html = "<div>Supplement</div>a physician of great name in Rome"
    key = {"page": 1409, "offset": 0}
    assert marker_positions(html, [key | {"sig": ""}], 50) == [(0, 1409)]
    assert marker_positions(html, [key | {"sig": "aphysicianofgreat"}], 50) == [(html.index("a phys"), 1409)]


def test_two_pages_that_open_on_one_line_print_their_numbers_one_under_the_other():
    from wikikit.render.page_markers import _drops
    html = "x" * 50 + "y" * 200 + "<p>" + "z" * 5
    assert _drops(html, [(0, 1), (50, 2), (50, 3), (250, 4), (256, 5)]) == [0, 1, 2, 0, 0]
