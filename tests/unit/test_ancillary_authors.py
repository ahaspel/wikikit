"""Author links on a book's prefatory pages: in the text and in its notes alike."""
from wikikit.render.ancillary import footnotes_html, render_pages

PAGE = ("Edited by [[Author:Sidney Lee|Sidney Lee]] and [[Author:George Clement Boase|G. C. Boase]]."
        "<ref>Cf. [[Author:Elizabeth Gaskell|Gaskell]]'s 'Life,' and [[Author:Sidney Lee|Lee]].</ref>")


def made(**kw) -> str:
    doc = render_pages([(1, PAGE)], 1, **kw)
    return doc.body_html + footnotes_html(doc.footnotes)


def test_a_note_carries_no_marks():
    out = made()
    assert "«" not in out
    assert "?q=Elizabeth%20Gaskell" in out


def test_only_the_books_own_writers_are_linked():
    out = made(contributors=frozenset({"Sidney Lee", "G. C. Boase"}))
    assert out.count("?q=Sidney%20Lee") == 2
    assert "?q=G.%20C.%20Boase" in out
    assert "Gaskell" in out and "Elizabeth" not in out
