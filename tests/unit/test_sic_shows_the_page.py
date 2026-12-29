"""A misprint a transcriber marked shows the page's reading, with nothing on it.

Readers want a clean text, not the wiki's history (user, 2026-12-28).  A plain
misprint is corrected in the book's `corrections.json`, whoever found it; the
rest (old spellings, quoted documents, corrections that are themselves wrong)
stand as printed.  Until then `{{SIC|lire|life}}` carried "[sic] 'life'" on hover.
"""
from wikikit.pipeline.stages.elements._content import (
    _content_parse, _wrap_content_extract)


def render(raw: str) -> str:
    _name, display, _tip = _content_parse(raw)
    return _wrap_content_extract(raw, display, None)


def test_the_reader_sees_the_page_and_no_mark():
    assert render("{{SIC|lire|life}}") == "lire"
    assert render("{{SIC|develope}}") == "develope"
    assert render("{{SIC|target=lire|texttip=life}}") == "lire"


def test_the_books_own_errata_are_apparatus_and_keep_their_note():
    out = render("{{tooltip|1804|Errata, 1904: 1812}}")
    assert out == "«SPAN[title:Errata, 1904: 1812]»1804«/SPAN»"


def test_the_genuinely_droppable_ones_still_drop():
    """A regression guard on the group `sic` just left.

    `lang`'s code and a drop-cap's size ARE metadata — no reader wants them —
    and moving sic must not sweep them along.
    """
    assert render("{{lang|fr|mot}}") == "mot"
    assert "«SPAN" not in render("{{lang|fr|mot}}")
    assert "«SPAN" not in render("{{di|J|4em}}")


# ---------------------------------------------------------------------------
# {{SIC}} and {{sic}} are DIFFERENT TEMPLATES.  Every expectation below was
# checked against Wikisource's own renderer, not inferred from the source.
# ---------------------------------------------------------------------------

def test_the_blank_template_renders_nothing():
    """`Template:Sic` is "INTENTIONALLY LEFT BLANK".

    It annotates the PRECEDING word for proofreaders and is invisible to
    readers, whatever arguments it is handed.  Lowercasing the template name
    collapsed it into `{{SIC}}` and printed its arguments as body text — live on
    the site: "maufacturedhide=y by fermenting with yeast".
    """
    for raw in ("{{sic}}", "{{Sic}}", "{{sic|hide=y}}",
                "{{sic|lowercase in original}}", "{{Sic|note}}"):
        assert render(raw) == "", f"{raw} should render nothing"


def test_a_tooltip_needs_something_to_hang_on():
    """No display text, no span.  A hint on nothing cannot be hovered."""
    assert "«SPAN" not in render("{{SIC|}}")
    assert "«SPAN" not in render("{{tooltip||hint}}")
