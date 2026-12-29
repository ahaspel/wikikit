"""`{{DNB lkpl}}` cites another book, so it prints — it does not link here.

The defect this locks down reached production. `{{DNB lkpl|Walsh, Peter|Dict.
Nat. Biog}}` sat in the TARGET_FIRST_LINK family, which is harvested
`display -> target` into the EB1911 alias table. A DNB citation is written the
other way round — the target is the PERSON, the display is always the same fixed
phrase — so the table learnt that the words "Dict. Nat. Biog." mean Peter Walsh,
and then linked that phrase to him in every article citing the DNB. Sixteen
articles shipped with a citation pointing at a stranger, each also listing
WALSH, PETER in its cross-reference panel.

Which stranger was decided by punctuation: `alias_table` drops any display
containing an apostrophe, so instances with the italics INSIDE the braces were
skipped and ones with them outside were kept; the trailing-period spelling went
to WALSINGHAM instead.

Both spellings below are verbatim from the scans (vol 22 p. 123, vol 28 p. 309).
"""
from __future__ import annotations


import pytest

from wikikit.pipeline.stages.elements import ElementContext, process_elements

PORSON = "See also R. C. Jebb in {{DNB lkpl|Porson, Richard|''Dict. Nat. Biog.''}}, and"
WALSH = "T. Carte, ''Life of Ormonde''; ''{{DNB lkpl|Walsh, Peter|Dict. Nat. Biog}}''. lix."
WALSINGHAM = ("evidence for the statement "
              "(''{{DNB lkpl|Walsingham, Francis (1530?-1590)|Dict. Nat. Biog.}}'')")
# What the walk actually receives: quote-runs converts '' to «I» in preprocess,
# so the display slot carries MARKUP by the time the classifier sees it.
PORSON_WALKED = ("See also R. C. Jebb in "
                 "{{DNB lkpl|Porson, Richard|«I»Dict. Nat. Biog.«/I»}}, and")


def walk(raw: str, volume: int = 22) -> str:
    return process_elements(raw, ElementContext(volume=volume))


@pytest.mark.parametrize("raw,gone", [
    (PORSON, "Porson, Richard"),
    (WALSH, "Walsh, Peter"),
    (WALSINGHAM, "Walsingham"),
    (PORSON_WALKED, "Porson, Richard"),
])
def test_dnb_citation_does_not_become_a_link(raw, gone):
    out = walk(raw)

    assert "«LN" not in out, f"DNB citation still emits a link marker: {out}"
    assert gone not in out, f"DNB page name leaked into the reader's text: {out}"


@pytest.mark.parametrize("raw", [PORSON, WALSH, WALSINGHAM, PORSON_WALKED])
def test_the_printed_citation_survives(raw):
    """The words on the page stay; only the link goes."""
    assert "Dict. Nat. Biog" in walk(raw)


def test_display_markup_is_preserved():
    """Italics are the page's own emphasis, not link chrome.

    [[feedback_when_in_doubt_carry]] — the display slot is recursed, so its
    markup must survive the unlinking.
    """
    assert "«I»" in walk(PORSON_WALKED)


def test_in_the_book_it_names_it_is_a_cross_reference(monkeypatch):
    """The DNB's own `{{DNB lkpl}}`: the book says so (`Corpus.own_link`)."""
    from wikikit.pipeline.stages.elements import _link
    book = type("Book", (), {"own_link": staticmethod(
        lambda raw: "Porson, Richard (DNB00)" if "DNB lkpl" in raw else None)})
    monkeypatch.setattr(_link, "current_corpus", lambda: book)

    assert "«LN:Porson, Richard (DNB00)|«I»Dict. Nat. Biog.«/I»«/LN»" in walk(PORSON_WALKED)
    inside = walk("of {{DNB lkpl|Porson, Richard|Richard Porson [q. v.]}}, and")
    assert "|Richard Porson«/LN» [q. v.], and" in inside              # the cue is not the link's
    late = walk("and {{DNB lkpl|Porson, Richard|Porson [q. v.] A rising by the island}}ers")
    assert "|Porson«/LN» [q. v.] A rising by the islanders" in late
    assert "«LN" not in walk("in {{DAB lkpl|Porson, Richard|Dict. of Austr. Biog.}}")


def test_eb1911_lkpl_still_links():
    """Control: the fix narrows ONE template, not the whole target-first family."""
    out = walk("see {{EB1911 lkpl|Aachen|Aix-la-Chapelle}} there", volume=1)

    assert "«LN" in out and "Aix-la-Chapelle" in out


def test_a_dated_target_is_the_books_to_settle():
    """"Evans, John (1767-1827)" has a year in it, as a citation does."""
    from wikikit.export.article_json import _xrefs_from_body
    said = []

    class Resolver:
        settle = staticmethod(lambda target, picked, person: said.append((target, person())) or "evans.json")
        adjudicated = staticmethod(lambda *a, **k: None)
        resolve_titled = staticmethod(lambda *a, **k: (None, None))
        resolve_person_named = staticmethod(lambda clue, self_fn: (clue, None))
    body = "by his friend, «LN:Evans, John (1767-1827) (DNB00)|John Evans«/LN» (1767–1827) [q. v.], and"
    refs = _xrefs_from_body(body, 1, Resolver, {"evans.json": 7}, "rees.json")
    assert [x.target_article_id for x in refs] == [7]
    assert said == [("Evans, John (1767-1827) (DNB00)", "John Evans (1767–1827)")]
