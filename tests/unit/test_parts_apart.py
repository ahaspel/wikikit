"""A book's numbered parts, run on in print, each shown on a line of its own."""
import dataclasses

import pytest

from wikikit import corpora
from wikikit.render import article as A

BODY = ("«TITLE:Achilles«/TITLE»«ANCHOR:i|I»I. a son of the Earth. («I»Ptol.«/I»)—«ANCHOR:ii|II»II. The "
        "preceptor of Chiron («I»Id.«/I»).—«ANCHOR:iii|III»III. The inventor—so they say—of the ostracism.")


def paragraphs(monkeypatch, apart):
    book = dataclasses.replace(corpora.current_corpus(), parts_apart=apart)
    monkeypatch.setattr(A, "current_corpus", lambda: book)
    html = A.render_article({"title": "Achilles", "volume": 1, "page_start": 19, "page_end": 19, "body": BODY},
                            target="site")
    return html.split('class="body-text"')[1].split('<p class="part">' if apart else "<p>")[1:]


@pytest.mark.parametrize("apart, count", [(True, 3), (False, 1)])
def test_each_numbered_part_begins_a_line_where_the_book_says_so(monkeypatch, apart, count):
    assert len(paragraphs(monkeypatch, apart)) == count


def test_the_dash_between_goes_and_every_other_dash_stays(monkeypatch):
    first, second, third = paragraphs(monkeypatch, True)
    assert "—" not in first + second
    assert 'id="section-iii"' in third and "inventor—so they say—of" in third
