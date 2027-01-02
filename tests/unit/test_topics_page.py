"""The Topics page: one page for every book that has an index of topics, and a
box for years where the book is one of lives."""
import dataclasses
import json
import re
import shutil
import subprocess

import pytest

import wikikit.link_resolver as L
import wikikit.site.build as B
from fixture_book import BARE

LIFE = {"dates": ["1700–1760", "life", 1700, False, 1760, False], "doubt": ["1700?–1760", "life", 1700, True, 1760, False],
        "fl": ["fl. 1700", "fl", 1700, False, 1700, False], "died": ["d. 1700", "died", None, False, 1700, False],
        "born": ["b. 1700", "born", 1700, False, None, False]}


def _page(monkeypatch, tmp_path, **book):
    (tmp_path / "site").mkdir(exist_ok=True)
    monkeypatch.setattr(B, "book_root", lambda: tmp_path)
    monkeypatch.setattr(B, "current_corpus", lambda: dataclasses.replace(
        BARE, site_dir="site", work_name="A Dictionary", edition_label="Second Edition", monogram="A", topics=True, analytics_code="", **book))
    return B.fill((B.PAGES / "topics.html").read_text(encoding="utf-8"), "topics.html")


def test_a_printed_index_links_its_scans_and_has_no_years(monkeypatch, tmp_path):
    page = _page(monkeypatch, tmp_path, topics_scans="vol=2&start=3")
    assert "scans.html?vol=2&amp;start=3&amp;back=topics.html" in page
    assert "life-dates" not in page and 'id="when"' not in page and '"source-note"' not in page and " articles`" in page


def test_a_book_of_lives_is_asked_by_year_and_says_whose_index_it_is(monkeypatch, tmp_path):
    page = _page(monkeypatch, tmp_path, topics_note="These groups are ours.", articles_are_people=True)
    assert "life-dates.js" in page and 'id="when"' in page and ">These groups are ours.</p>" in page
    assert "View\n        source scans" not in page and " lives`" in page


def test_only_a_book_with_topics_serves_the_page(monkeypatch, tmp_path):
    (tmp_path / "site").mkdir()
    for name in B.BOOK_PAGES:
        (tmp_path / "site" / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(B, "book_root", lambda: tmp_path)
    for has in (True, False):
        monkeypatch.setattr(B, "current_corpus", lambda: dataclasses.replace(BARE, site_dir="site", topics=has))
        assert (B.TOPIC_PAGES <= B._sources().keys()) is has


def test_links_are_settled_by_the_books_own_index_only(monkeypatch, tmp_path):
    toc = tmp_path / "toc.json"
    toc.write_text(json.dumps({"categories": [{"name": "Arts", "articles": [{"filename": "a.json"}]}]}), encoding="utf-8")
    monkeypatch.setattr(L, "CLASSIFIED_TOC", toc)
    monkeypatch.setattr(L, "current_corpus", lambda: BARE)
    assert L.load_topic_map() == {"a.json": {"Arts"}}
    monkeypatch.setattr(L, "current_corpus", lambda: dataclasses.replace(BARE, topics_note="Ours."))
    assert L.load_topic_map() == {}


def _ask(cases):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = ("const D=require(process.argv[1]);const c=JSON.parse(require('fs').readFileSync(0,'utf8'));"
              "console.log(JSON.stringify(c.map(([l,e,y])=>{const a=D.parse(e,y);return a?D.match(l,a):'unread'})))")
    run = subprocess.run([node, "-e", script, str(B.PAGES / "life-dates.js")], input=json.dumps(cases), capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_who_was_alive_born_or_dead():
    cases = [("dates", "alive", "1750", "surely"), ("dates", "alive", "1761", None), ("dates", "alive", "1755-1800", "surely"),
             ("dates", "born", "1700", "surely"), ("dates", "died", "1750–60", "surely"), ("dates", "born", "1701", None),
             ("doubt", "alive", "1705", "possibly"), ("doubt", "alive", "1710", "surely"), ("doubt", "born", "1700", "possibly"),
             ("fl", "alive", "1700", "surely"), ("fl", "alive", "1715", "possibly"), ("fl", "born", "1700", None),
             ("died", "alive", "1700", "surely"), ("died", "alive", "1650", "possibly"), ("died", "alive", "1701", None),
             ("born", "alive", "1750", "possibly"), ("born", "died", "1750", None),
             ("dates", "alive", "about 1750", "unread"), ("dates", "alive", "1760-1750", "unread")]
    got = _ask([[LIFE[life], event, years] for life, event, years, _ in cases])
    assert [(c[:3], g) for c, g in zip(cases, got)] == [(c[:3], c[3]) for c in cases]


def test_the_page_has_no_token_left():
    text = (B.PAGES / "topics.html").read_text(encoding="utf-8")
    assert len(re.findall(r"@@if ", text)) == text.count("@@end@@")
