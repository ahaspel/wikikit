"""The names a reader knows an article by (`wikikit.known_as`): attached to one
article each, searched, and shown beside the printed title."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import wikikit.site
from wikikit.known_as import attach

SCRIPT = Path(wikikit.site.__file__).with_name("pages") / "search-api.js"


def article(title, *parts):
    return {"title": title, "article_type": "article",
            "rendered_html": "".join(f'<span id="section-{p}"></span>' for p in parts)}


def test_a_name_goes_to_its_article_and_part():
    livius, leda = article("Livius", "i", "iv"), article("Leda")
    assert attach([livius, leda], {"Livius": {"Livy": "IV", "The Livii": ""}}) == 2
    assert livius["known_as"] == [{"name": "Livy", "section": "iv"}, {"name": "The Livii"}]
    assert "known_as" not in leda


@pytest.mark.parametrize("names", [{"Horatius": {"Horace": ""}}, {"Livius": {"Livy": "V"}},
                                   {"Agathocles": {"x": ""}}])
def test_a_name_that_leads_nowhere_or_two_ways_stops_the_build(names):
    with pytest.raises(ValueError):
        attach([article("Livius", "i"), article("Agathocles"), article("Agathocles")], names)


RUN = """
global.window = {};
const [file, hits, queries] = JSON.parse(require("fs").readFileSync(0, "utf8"));
eval(require("fs").readFileSync(file, "utf8").replace(/@@[^@]*@@/g, "x"));
const S = window.BritannicaSearch;
console.log(JSON.stringify(queries.map(q => S.rankHits(JSON.parse(JSON.stringify(hits)), q)
  .map(h => [S.hitTitle(h) + S.hitAnchor(h), h._titleMatches]))));
"""


def test_a_result_says_which_name_it_was_found_by():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    hits = [{"title": "Dium", "body": "Livy and Livy"},
            {"title": "Livius", "body": "", "known_as": [{"name": "Livy", "section": "iv"}]}]
    run = subprocess.run([node, "-e", RUN], input=json.dumps([str(SCRIPT), hits, ["livy", "Livius"]]),
                         capture_output=True, encoding="utf-8", check=True)
    livy, livius = json.loads(run.stdout)
    assert livy == [["Livius (Livy)#section-iv", 1], ["Dium", 0]]
    assert livius[0] == ["Livius", 1]      # by its own title: nothing to add
