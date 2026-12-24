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


def matched(cases):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    run = subprocess.run([node, "-e", RUN], input=json.dumps([str(SCRIPT), cases]),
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
