"""`LinkResolver.adjudicated`: a person's ruling on what a reference names."""
import pytest

from wikikit.link_resolver import LinkResolver


@pytest.fixture
def resolver():
    r = LinkResolver.__new__(LinkResolver)          # no corpus: only the rulings
    r._adjudged = {
        (None, "WEALTH OF NATIONS"): "smith.json",
        (None, "GEOFFREY MARTEL"): "geoffrey.json",
        (None, "PARABANIC ACID"): "",
        ("painting.json", "MILLET"): "painter.json",
        ("spain.json", "WILLIAM OF ORANGE"): "silent.json",
        (None, "WILLIAM OF ORANGE"): "third.json",
    }
    return r


def test_a_ruling_is_met_at_the_end_of_a_stamped_window(resolver) -> None:
    window = "Finally the victory gained by Geoffrey Martel"
    assert resolver.adjudicated(window, window=True) == ("geoffrey.json", "GEOFFREY MARTEL")


def test_a_linked_name_is_never_cut(resolver) -> None:
    assert resolver.adjudicated("The Wealth of Nations") is None
    assert resolver.adjudicated("Wealth of Nations") == ("smith.json", "WEALTH OF NATIONS")


def test_a_ruling_can_be_to_link_nothing(resolver) -> None:
    assert resolver.adjudicated("N<sub>2</sub>O oxidizes it to parabanic acid", window=True) == ("", "PARABANIC ACID")


def test_a_ruling_for_one_article_stays_in_it(resolver) -> None:
    assert resolver.adjudicated("Millet", self_fn="painting.json", window=True)[0] == "painter.json"
    assert resolver.adjudicated("millet", self_fn="africa.json", window=True) is None


def test_the_articles_own_ruling_is_met_before_the_general_one(resolver) -> None:
    ask = lambda fn: resolver.adjudicated("William of Orange", self_fn=fn, window=True)[0]
    assert (ask("spain.json"), ask("england.json")) == ("silent.json", "third.json")


def test_a_windows_last_word_may_be_a_plural_of_the_title(resolver) -> None:
    resolver.title_by_fn = {"h": "HORNFELS", "n": "NITRIC ACID"}
    assert resolver._holds_last_word("KNOWN AS HORNFELSES", "h")
    assert not resolver._holds_last_word("NITRIC ACID OXIDIZES IT", "n")


@pytest.mark.parametrize("window, cut, linked", [
    ("the so-called sea-serpents", "SEA SERPENTS", "sea-serpents"),
    ("M. Saint-Marc-Girardin in the", "MARC GIRARDIN", "Saint-Marc-Girardin"),
    ("the X-Ray Treatment", "RAY TREATMENT", "X-Ray Treatment"),
    ("in 1876—Joseph Glanvill", "JOSEPH GLANVILL", "Joseph Glanvill"),
    ("the victory of Geoffrey Martel", "GEOFFREY MARTEL", "Geoffrey Martel"),
])
def test_the_link_covers_the_name_and_only_the_name(window, cut, linked) -> None:
    from wikikit.export.article_json import _cut_span
    a, b = _cut_span(window, cut)
    assert window[a:b] == linked
