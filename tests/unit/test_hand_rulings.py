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
