"""A book of lives: who "[q. v.]" means, by the name before it and all that
tells its bearer from his namesakes (`Corpus.articles_are_people`)."""
import dataclasses

import pytest

import wikikit.corpora as corpora
from fixture_book import BARE
from wikikit.pipeline.stages.elements._people import stamp_people
from wikikit.pipeline.stages.elements._references import stamp_names_before
from wikikit.xrefs.cues import after, before
from wikikit.xrefs.extractor import extract_xrefs
from wikikit.xrefs.people import PeopleIndex, named, years

LIVES = {
    "roscoe": (49, "ROSCOE, WILLIAM", "(1753-1831), historian, was born at Liverpool."),
    "caldwell": (49, "ROSCOE, WILLIAM CALDWELL", "(1823-1859), poet, grandson of William Roscoe."),
    "temple1": (56, "TEMPLE, SIR WILLIAM", "(1555-1627), provost of Trinity College, Dublin."),
    "temple2": (56, "TEMPLE, SIR WILLIAM", "(1628-1699), statesman, son of Sir John Temple."),
    "murray1": (39, "MURRAY, WILLIAM", "first Earl of Dysart (1600?-1651)."),
    "murray2": (39, "MURRAY, WILLIAM", "first Earl of Mansfield (1705-1793), judge."),
    "catton1": (9, "CATTON, CHARLES", "the elder (1728-1798), painter."),
    "catton2": (9, "CATTON, CHARLES", "the younger (1756-1819), painter, son of Charles Catton."),
    "hope1": (27, "HOPE, JOHN", "(1725-1786), botanist, taught James Edward Smith at Edinburgh."),
    "hope2": (27, "HOPE, JOHN", "(1739-1785), miscellaneous writer."),
    "smith": (53, "SMITH, SIR JAMES EDWARD", "(1759-1828), botanist."),
    "nesbit": (40, "NESBIT, ANTHONY", "(1778-1859), schoolmaster."),
    "nesbit2": (40, "NESBIT, JOHN COLLIS", "(1818-1862), chemist, son of Anthony Nesbit."),
    "henryson": (26, "HENRYSON, ROBERT", "(1430?-1506?), Scottish poet."),
    "henderson": (25, "HENDERSON, ROBERT", "(1430?-1506?), Scottish poet. [See Henryson.]"),
    "bright1": (6, "BRIGHT, RICHARD", "(1789-1858), physician."),
    "bright2": (64, "BRIGHT, RICHARD", "(1811-1889), statesman."),
}


@pytest.fixture(scope="module")
def index():
    rows = [{"filename": k, "title": t, "volume": v, "article_type": "article",
             "body_length": len(b.split()) if "[See" in b else 500} for k, (v, t, b) in LIVES.items()]
    return PeopleIndex(rows, lambda fn: LIVES[fn][2], frozenset({64}))


@pytest.mark.parametrize("text, clue", [
    ("under the command of Sir Robert Napier", "Sir Robert Napier"),
    ("he married. When John Newton", "When John Newton"),
    ("Sir William Temple (1628–1698)", "Sir William Temple (1628–1698)"),
    ("and William Murray, first earl of Mansfield", "William Murray, first earl of Mansfield"),
    ("by the advice of his uncle Benjamin", "uncle: Benjamin"),
    ("in 1726. Richard Grafton", "Richard Grafton"),
])
def test_the_name_is_read_with_what_qualifies_it(text, clue):
    who = named(text)
    assert who.clue == clue
    assert text[who.start:who.end] in clue


def test_no_name_before_the_cue():
    assert named("daughter of the first earl") is None


@pytest.mark.parametrize("clue, whose", [
    ("William Roscoe", "roscoe"),                                   # not William Caldwell
    ("Sir William Temple (1628–1698)", "temple2"),                  # a year out
    ("Sir William Temple", None),                                   # either
    ("William Murray, first earl of Mansfield", "murray2"),
    ("Charles Catton the elder", "catton1"),
    ("When William Roscoe", "roscoe"),
    ("Robert Henderson", "henryson"),                               # where the stub points
    ("Robert Browning", None),
    ("filed: William Murray; first Earl of Mansfield", "murray2"),
    ("filed: Sir William Temple; 1628-1699", "temple2"),
    ("filed: John Hope; d. 1785", "hope2"),
])
def test_whose_life_it_names(index, clue, whose):
    assert index.find(clue)[0] == whose


def test_a_stub_that_names_a_surname_means_himself(index):
    assert index.find("filed: Henryson; ", "henderson")[0] == "henryson"
    assert index.find("filed: Roscoe; ", "smith")[0] is None


def test_only_the_name_is_linked(index):
    assert index.find("When William Roscoe") == ("roscoe", "William Roscoe")


def test_kin_by_a_first_name_alone(index):
    assert index.find("father: Anthony", "nesbit2")[0] == "nesbit"


def test_of_namesakes_the_one_who_speaks_of_him(index):
    assert index.find("John Hope", "smith")[0] == "hope1"


def test_a_supplement_is_meant_only_where_the_mark_says_so(index):
    assert index.find("Richard Bright", "roscoe")[0] == "bright1"
    assert index.find("Richard Bright", "roscoe", (64,))[0] == "bright2"


def test_years():
    assert years("(1430?-1506?)") == (1430, 1506)
    assert years("d. 1742") == (None, 1742)
    assert years("of Durham") == (None, None)


@pytest.fixture
def book_of_lives(monkeypatch):
    book = dataclasses.replace(BARE, articles_are_people=True, reference_cues=(
        *before("[q. v.]"), *before("[q. v. Suppl. I]", volumes=(64, 65)),
        *after("[see", small_caps=True)))
    monkeypatch.setattr(corpora, "current_corpus", lambda: book)


@pytest.mark.parametrize("body, stamped", [
    ("met John Hope («I»d«/I». 1786) [q. v.]", "met «LN[person]:John Hope (d. 1786)|John Hope«/LN» («I»d«/I». 1786) [q. v.]"),
    ("by John Bright [q. v. Suppl. I].", "by «LN[person]:John Bright [64-65]|John Bright«/LN» [q. v. Suppl. I]."),
    ("by «LN:x.json|Hope, John|John Hope«/LN» (1725–1786) [q. v.]", None),
    ("«P»the first earl [q. v.]", None),
])
def test_the_stamp(book_of_lives, body, stamped):
    assert stamp_people(body) == (stamped or body)
    assert stamp_names_before(body) == body                # not read twice


@pytest.mark.parametrize("body, stamped", [
    ("[See under «SC»Talbot, Richard de«/SC», second «SC»Baron Talbot«/SC».]",
     "[See under «SC»«LN[person]:filed: Richard de Talbot; second Baron Talbot|Talbot, Richard de«/LN»«/SC», second «SC»Baron Talbot«/SC».]"),
    ("[see «SC»Hope, John«/SC», «I»d«/I». 1785; «SC»Bright, John«/SC», Suppl. I]",
     "[see «SC»«LN[person]:filed: John Hope; d. 1785|Hope, John«/LN»«/SC», «I»d«/I». 1785; "
     "«SC»«LN[person]:filed: John Bright; Suppl. I [64-65]|Bright, John«/LN»«/SC», Suppl. I]"),
    ("[see «SC»Walpole«/SC», «I»Letters«/I», v. 63]", None),
    ("see «SC»Hope, John«/SC»", None),
    ("[see under «LN:x.json|Hope, John|«SC»Hope, John«/SC»«/LN»]", None),
])
def test_a_pointer_names_him_as_filed(book_of_lives, body, stamped):
    assert stamp_people(body) == (stamped or body)


def test_a_bracket_never_closed_stops_at_the_next(book_of_lives):
    out = stamp_people("[see «SC»Hope, John«/SC». He [see «SC»Pitt, George«/SC»] came")
    assert out.count("Hope, John") == out.count("Pitt, George") == 1


def test_the_clue_reaches_the_resolver(book_of_lives):
    (ref,) = extract_xrefs(stamp_people("John Hope (1725–1786) [q. v.]"))
    assert (ref["xref_type"], ref["display"]) == ("person", "John Hope (1725–1786)")


def test_another_book_is_untouched(monkeypatch):
    monkeypatch.setattr(corpora, "current_corpus", lambda: dataclasses.replace(BARE, reference_cues=before("[q. v.]")))
    assert stamp_people("John Hope [q. v.]") == "John Hope [q. v.]"


MORE = {
    "duncombe": (16, "DUNCOMBE, JOHN", "(1729-1786), miscellaneous writer."),
    "duncumb": (16, "DUNCUMB, JOHN", "(1765-1839), topographer."),
    "duncombe see": (16, "DUNCOMBE, JOHN", "(1765-1839), topographer. [See Duncumb.]"),
    "halliwell": (24, "HALLIWELL, afterwards HALLIWELL-PHILLIPPS, JAMES ORCHARD", "(1820-1889), antiquary."),
    "tadema": (67, "TADEMA, SIR LAWRENCE ALMA-", "(1836-1912), painter."),
    "grenville": (23, "GRENVILLE, GEORGE", "(1712-1770), statesman."),
    "nugent": (23, "GRENVILLE, GEORGE NUGENT-TEMPLE-", "(1753-1813), first Marquis of Buckingham."),
    "of salisbury": (29, "JOHN", "(d. 1180), called of Salisbury, bishop of Chartres."),
    "salisbury": (50, "SALISBURY, JOHN", "(1500?-1573), bishop of Sodor and Man."),
    "lennox1": (54, "STEWART or STUART, SIR JOHN", "Lord Darnley and first (or ninth) Earl of Lennox (d. 1495)."),
    "lennox3": (54, "STEWART, JOHN", "third or eleventh Earl of Lennox (d. 1526)."),
    "davis": (14, "DAVIS, JOHN", "(d. 1622), navigator."),
    "davys": (14, "DAVYS, JOHN", "(1550?-1605), navigator."),
    "davis see": (14, "DAVIS, JOHN", "(1550?-1605), navigator. [See Davys.]"),
    "harcourt": (24, "HARCOURT, alias PERSALL, JOHN", "(1632-1702), jesuit."),
    "hope": (27, "HOPE (afterwards BERESFORD-HOPE), ALEXANDER JAMES", "(1820-1887), politician."),
    "parnell": (43, "PARNELL, WILLIAM, afterwards PARNELL-HAYES", "(d. 1821), controversialist."),
    "hamilton1": (24, "HAMILTON, JAMES", "first Duke of Abercorn (1811-1885)."),
    "hamilton2": (70, "HAMILTON, JAMES", "second Duke of Abercorn (1838-1913)."),
    "abercorn": (70, "ABERCORN", "second Duke of (1838-1913). [See Hamilton, James.]"),
    "abercorn3": (70, "ABERCORN", "Dukes of. [See Hamilton, James.]"),
}


@pytest.mark.parametrize("clue, source, who", [
    ("John Duncombe", None, "duncombe"),                # filed so, before one a pointer calls so
    ("John Duncombe (1765-1839)", None, "duncumb"),
    ("James Orchard Halliwell", None, "halliwell"),     # "afterwards" is no forename
    ("James Orchard Halliwell-Phillipps", None, "halliwell"),
    ("Sir Lawrence Alma-Tadema", None, "tadema"),
    ("Sir Lawrence Tadema", None, "tadema"),
    ("John Persall", None, "harcourt"),
    ("George Grenville", None, "grenville"),            # the double name is no rival to it
    ("George Nugent-Temple-Grenville", None, "nugent"),
    ("George N. T. Grenville", None, "nugent"),
    ("John of Salisbury", None, "of salisbury"),
    ("Dr. John Salisbury", None, "salisbury"),
    ("John Stewart, third earl of Lennox", None, "lennox3"),
    ("John Stewart, first earl of Lennox", None, "lennox1"),
    ("John Davis", None, "davis"),
    ("Sir John Davis", None, None),                     # neither is a knight
    ("Alexander James Beresford-Hope", None, "hope"),
    ("William Parnell", None, "parnell"),
    ("filed: James Hamilton; ", "abercorn", "hamilton2"),       # the pointer's own dates tell
    ("filed: James Hamilton; ", "abercorn3", None),
])
def test_a_name_filed_in_more_than_one_way(clue, source, who):
    rows = [{"filename": k, "title": t, "volume": v, "article_type": "article",
             "body_length": len(b.split()) if "[See" in b else 500} for k, (v, t, b) in MORE.items()]
    assert PeopleIndex(rows, lambda fn: MORE[fn][2]).find(clue, source)[0] == who


def test_a_name_already_a_link_is_not_stamped_again(book_of_lives):
    for body in ("of «AL:Bernardino Ochino|Bernardino Ochino«/AL» [q. v.], published",
                 "of «LN:Elliott, Henry (DNB00)|Henry Elliott [q. v.]«/LN», and"):
        assert stamp_people(body) == body


def test_who_a_link_names_is_read_with_what_stands_about_it():
    from wikikit.pipeline.stages.elements._people import clue_of_link
    body = "He left a son, «LN:Falconer, Thomas (DNB00)|Thomas Falconer«/LN», M.D. (1772–1839) [q. v.], and"
    a, b = body.index("«LN"), body.index("«/LN»") + 5
    assert clue_of_link(body, a, b, "Thomas Falconer") == "son: Thomas Falconer, M.D. (1772–1839)"
