"""The site's one matcher (`search-api.js`), run as the browser runs it: a
query finds a word however it is accented or ligatured, and what is marked is
the word as printed."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import wikikit.site

SCRIPT = Path(wikikit.site.__file__).with_name("pages") / "search-api.js"
RUN = """
global.window = {};
const [file, cases] = JSON.parse(require("fs").readFileSync(0, "utf8"));
eval(require("fs").readFileSync(file, "utf8").replace(/@@[^@]*@@/g, "x"));
const S = window.BritannicaSearch;
console.log(JSON.stringify(cases.map(([t, q]) =>
  [S.findMatches(t, q).map(([a, b]) => t.slice(a, b)), S.ftCountMatches(t, q), S.markMatches(t, q)])));
"""


#: hits as the server returns them, ranked, and each one's snippet
RANK = RUN.split("console.log")[0] + """
const [hits, q] = cases;
const kept = hits.filter(h => S.answers(h, q));
console.log(JSON.stringify(S.rankHits(kept, q).map(h =>
  [h.title, h._words, S.snippet(h.body, q, 4, 4, null, h._words)])));
"""


def matched(cases, run=RUN):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    run = subprocess.run([node, "-e", run], input=json.dumps([str(SCRIPT), cases]),
                         capture_output=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


def test_a_word_is_found_and_marked_as_printed():
    cases = {
        ("Æneas fled; ÆNEAS wept", "aeneas"): ["Æneas", "ÆNEAS"],
        ("a son of Æneas", "Æneas"): ["Æneas"],
        ("in ZÜRICH, Zurich", "zürich"): ["ZÜRICH", "Zurich"],
        ("Agathoty\u0306chus.", "agathoty"): ["Agathoty\u0306"],   # its loose breve with it
        ("the city of Crotōna”", "crotona"): ["Crotōna"],          # the quote mark is not it
        ("He won the “battle of Hastings”", '"battle of hastings"'): ["battle of Hastings"],
        ("aeaea", "ae"): ["ae", "ae"],
        ("Ææ", "ea"): ["Ææ"],
        ("nothing here", "leda"): [],
        ("anything", "  "): [],
    }
    for (case, want), (found, count, _) in zip(cases.items(), matched(list(map(list, cases)))):
        assert found == want, case
        assert count == len(want), case


def test_marking_escapes_the_text():
    [(_, _, html)] = matched([["a <b> & Æneas's", "aeneas"]])
    assert html == "a &lt;b&gt; &amp; <mark>Æneas</mark>&#39;s"


def ranked(hits, q):
    return matched([[{"title": t, "body": b} for t, b in hits], q], RANK)


BLACKMORE = ("BLACKMORE, RICHARD", "granddaughter of Philip Doddridge; the family owned Nottage Court, Newton")


def test_words_standing_apart_are_found_after_the_phrase():
    hits = [("VICTORIA", "the court; Doddridge; at Nottage"), BLACKMORE, ("KNIGHT", "of Nottage Court Doddridge spoke")]
    assert [(t, w) for t, w, _ in ranked(hits, "Nottage Court Doddridge")] == [
        ("KNIGHT", False), ("VICTORIA", True), ("BLACKMORE, RICHARD", True)]


def test_quoted_words_are_found_only_in_their_order():
    assert ranked([BLACKMORE], '"Doddridge Nottage"') == []
    assert ranked([BLACKMORE], 'Doddridge "Court Nottage"') == []
    [(_, words, _)] = ranked([BLACKMORE], 'Doddridge "Nottage Court"')
    assert words


def test_a_title_holding_all_the_words_is_a_title_match():
    hits = [("ORME, ROBERT", "wrote of Robert Clive"), ("CLIVE, ROBERT", "was born")]
    assert [t for t, *_ in ranked(hits, "robert clive")] == ["CLIVE, ROBERT", "ORME, ROBERT"]


def test_whole_words_only_but_the_last_may_be_unfinished():
    assert ranked([("X", "a partial heart; Clive")], "art Clive") == []
    assert ranked([("X", "the art of Lord Clive")], "Clive art")
    assert ranked([("X", "Clive the partisan")], "Clive part")
    assert ranked([("X", "Clive the partisan")], "part Clive") == []


def test_small_words_are_neither_asked_for_nor_marked():
    [(_, words, html)] = ranked([("X", "the siege. At Trichinopoly")], "siege of Trichinopoly")
    assert words and html == "the <mark>siege</mark>. At <mark>Trichinopoly</mark>"


def test_the_snippet_is_where_the_words_stand_nearest_together():
    body = "Clive was born. " + "x " * 40 + "Then Æneas met Clive here. " + "y " * 40
    [(_, _, html)] = ranked([("X", body)], "aeneas clive")
    assert html.count("<mark>") == 2 and "<mark>Æneas</mark>" in html and "born" not in html
    [(_, _, far)] = ranked([("X", "Clive " + "x " * 40 + "Æneas")], "aeneas clive")
    assert far.count("\u2026") == 1 and far.count("<mark>") == 2


def test_a_misspelling_the_server_guessed_at_is_dropped():
    assert ranked([("X", "Longworth and Clive")], "Longworht Clive") == []


def test_a_snippet_halves_no_word():
    [(_, _, html)] = ranked([("X", "received at the siege, when Henry died of wounds")], "siege when")
    assert html == "\u2026the <mark>siege</mark>, <mark>when</mark>\u2026"
    [(_, _, html)] = ranked([("X", "neighbourhood of Trichinopoly afterwards")], "Trichinopoly")
    assert html == "\u2026of <mark>Trichinopoly</mark>\u2026"


NOTED = RUN.split("console.log")[0] + """
const [hits, q] = cases;
const kept = hits.filter(h => S.answers(h, q));
console.log(JSON.stringify(S.rankHits(kept, q).map(h =>
  [h.title, h._words, S.hitAnchor(h), S.hitSnippet(h, q, 8, 8), h._matchCount])));
"""


def test_a_footnote_answers_as_a_footnote():
    hits = [{"title": "NOTED", "body": "He died.", "notes": ["Errata: read 1649", "curate in charge of Barkby"]},
            {"title": "BOTH", "body": "a curate in charge here", "notes": ["again curate in charge"]},
            {"title": "NONE", "body": "a curate", "notes": ["Barkby"]}]
    assert matched([hits, "curate in charge"], NOTED) == [
        ["BOTH", False, "", "a <mark>curate in charge</mark> here", 2],
        ["NOTED", False, "#fn-2", "<i>Note 2:</i> <mark>curate in charge</mark> of…", 1]]
    # words apart, all in one note; then divided between the text and a note
    got = matched([hits, "barkby curate"], NOTED)
    assert [(t, w, a) for t, w, a, *_ in got] == [("NOTED", True, "#fn-2"), ("NONE", True, "#fn-1")]
