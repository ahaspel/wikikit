"""An editor's introduction, from its plain text."""
from wikikit.site.prose import render


def article(name, paragraph):
    return {"PLATO": ("/article/p", "Plato"), "VIRGILIUS": ("/article/v", "Virgilĭus"),
            "Plato": ("/article/p", "Plato")}.get(name)


def test_names_are_linked_and_other_capitals_left():
    p = render("Read PLATO, and {{Virgil|VIRGILIUS}}, not {{Nobody}} or OCR.", article)
    assert p.html == ('<p>Read <a href="/article/p">PLATO</a>, and <a href="/article/v">Virgil</a>, '
                      "not Nobody or OCR.</p>")
    assert p.links == [("VIRGILIUS", "Virgilĭus"), ("PLATO", "Plato")] and p.unlinked == ["Nobody"]


def test_paragraphs_headings_italics_links_and_the_writers_notes():
    p = render("# a note\nOne\nline. ---The plates.---\n\n*Two* & [three](https://x.org/A_B).", article)
    assert p.headings == [("the-plates", "The plates.")]
    assert p.html == ('<p>One line. <span class="shoulder-heading" id="the-plates">The plates.</span></p>\n'
                      '<p><em>Two</em> &amp; <a href="https://x.org/A_B">three</a>.</p>')


def test_a_signature_keeps_its_lines_and_the_writers_name_unlinked():
    p = render("PLATO JONES\n:New York\n::1 January", lambda n, _: ("/a", n), frozenset({"PLATO JONES"}))
    assert p.html == "<p>PLATO JONES<br>&emsp;&emsp;New York<br>&emsp;&emsp;&emsp;&emsp;1 January</p>"


def test_only_the_writers_notes_is_nothing_written():
    assert render("# write here\n\n# and here\n", article).html == ""
