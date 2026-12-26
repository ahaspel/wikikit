"""Paragraphs run on in print, a long dash between (`wikikit.render.run_on`)."""
import pytest

from wikikit.render.run_on import break_at_dashes


@pytest.mark.parametrize("text, shown", [
    # after a finished sentence, or the bracket or quotation that ends one
    ("under the Roman power.—It is believed", "under the Roman power.«P»It is believed"),
    ("(«I»Hist.«/I», vol. 1.)—The promontory", "(«I»Hist.«/I», vol. 1.)«P»The promontory"),
    ("“equally so.”—With respect", "“equally so.”«P»With respect"),
    ("a satyric drama.——3. Πέρσαι is so called", "a satyric drama.«P»3. Πέρσαι is so called"),
    # a bracket worn away far back holds nothing in
    ("(«I»Livy«/I», 3. He was king.—The next year", "(«I»Livy«/I», 3. He was king.«P»The next year"),
])
def test_a_dash_between_paragraphs_breaks(text, shown):
    assert break_at_dashes(text) == shown


@pytest.mark.parametrize("text", [
    "the island—a clear proof that he was there",                      # mid-sentence
    "(«I»Herod.«/I», 8, 33.—«I»Strabo«/I», 251.)",                     # citations, bracketed
    "Consult «I»Pind.«/I», «I»Ol.«/I», 3.—«I»Theocrit.«/I», «I»Idyll.«/I», 25.",   # and bare
    "in 1390. «I»M. Duc.«/I», p. 70.—«I»Chalcond.«/I», p. 33.) The place is now called",   # ( worn away
    "(«I»Appian«/I», 1, 88.—«I»Oros.«/I», 5, 20.«P»VI. Domitius, apparently a son",   # ) worn away
    "«I»Greece.—A Tour«/I» was printed",                               # inside italics
])
def test_every_other_dash_stays(text):
    assert break_at_dashes(text) == text
