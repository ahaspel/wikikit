"""What a download says of its book is the book's: who transcribed it, whether
it has a DOI, and the line that says it is not yet proofread."""
import dataclasses

import pytest

from fixture_book import BARE
from wikikit import corpora
from wikikit.corpora import Transcriber
from wikikit.epub.fts import fold
from wikikit.export import tei

OURS = Transcriber("transcription", "fixture.example", "Read from its scans by {host}.")
ARTICLE = {"stable_id": "01-0001-abc", "title": "Leda", "volume": 1, "page_start": "1", "page_end": "1",
           "body": "a daughter of Thestius.", "source_quality": {"lowest_level": 3, "transcribed_pages": [1]}}


@pytest.fixture
def book(monkeypatch):
    def use(**facts):
        made = dataclasses.replace(BARE, **facts)
        monkeypatch.setattr(corpora, "_BOOK", made)
        monkeypatch.setattr(corpora, "_BOOK_PATH", [corpora.settings.corpus])
        return made
    return use


def test_the_credit_is_the_books_own(book):
    book(transcriber=OURS)
    assert tei.transcriber_credit() == ('<respStmt xml:id="transcription"><resp>transcription</resp>'
                                        "<orgName>fixture.example</orgName></respStmt>")


def test_no_doi_before_the_deposit(book):
    book()
    assert tei.doi_idno() == ""
    book(concept_doi="10.5281/zenodo.1")
    assert "zenodo.1" in tei.doi_idno()


@pytest.mark.parametrize("says", [True, False])
def test_a_book_may_leave_out_the_proofreading_line(book, monkeypatch, says):
    made = book(transcription_notice=says, transcriber=OURS)
    monkeypatch.setattr(type(made), "template", lambda self, name, **values: "<sourceDesc/>")
    assert ("not yet been proofread" in tei._header(ARTICLE)) is says


def test_a_ligature_is_found_by_its_letters():
    assert fold("Ægyptus") == fold("Aegyptus") == "aegyptus" and fold("Œnone") == "oenone"


def test_starred_and_long_page_numbers_do_not_disorder_the_book():
    """Page numbers that are text ("1032", "89*") are ordered by the scan."""
    from wikikit.export.article_json import book_order
    rows = [{"title": t, "volume": 1, "page_start": p, "page_end": p, "ws_page_start": leaf, "ws_page_end": leaf}
            for t, p, leaf in (("Philippus", "1032", 1050), ("Alpha", "89*", 99), ("Abantis", "9", 19), ("Abæ", "9", 19))]
    assert [r["title"] for r in sorted(rows, key=lambda r: book_order(r, r["title"]))] \
        == ["Abæ", "Abantis", "Alpha", "Philippus"]


def test_a_gap_inside_a_signature():
    from wikikit.site.prose import render
    assert render("::New York ::April 16.", lambda n, p: None).html \
        == "<p>&emsp;&emsp;&emsp;&emsp;New York&emsp;April 16.</p>"


def test_list_items_are_parted_for_a_readers_own_search():
    # Thorium searches a page's raw text: PINDARPLATOPLUTARCH, before this
    import re
    from wikikit.epub.build import xhtml_doc
    page = xhtml_doc("Greek", "<h1>Greek</h1><ul><li><a>PINDAR</a></li><li><a>PLATO</a></li></ul><p>a <i>b</i>c</p>")
    text = re.sub(r"<[^>]+>", "", page.split("<body>")[1])
    assert text.split() == ["Greek", "PINDAR", "PLATO", "a", "bc"]


def test_both_search_pages_keep_and_recall_the_last_search():
    from pathlib import Path
    import wikikit.epub.build as build
    source = Path(build.__file__).read_text(encoding="utf-8")
    assert source.count("+ remember_js() +") == source.count('"recall();\\n"') == 2
    assert source.count(" keep(document") == source.count(" keep(q);") == 1


@pytest.mark.parametrize("first, last, name", [
    ("PLATE", "PLATTSMOUTH", "PLATE-to-PLATTSMOUTH-0652.xhtml"),
    ("ROME", "ROME", "ROME-0652.xhtml"),
    ("ADAMS, JOHN", "ADAMS, SAMUEL", "ADAMS-JOHN-to-ADAMS-SAMUEL-0652.xhtml"),
    ("Ægyptus", "Ætolĭa", "AEgyptus-to-AEtolia-0652.xhtml"),
    ("Ω", "Ω", "0652.xhtml"),
])
def test_a_page_is_named_for_its_articles(first, last, name):
    from wikikit.epub.build import page_file_name
    assert page_file_name(first, last, 652) == name


def test_an_article_marks_what_was_searched_for():
    import json, shutil, subprocess
    from wikikit.epub.fts import FOUND_JS
    if not shutil.which("node"):
        pytest.skip("needs node")
    dom = """
function T(v){return {nodeType:3,nodeValue:v,nextSibling:null};}
function E(tag,kids){var e={nodeType:1,localName:tag,nextSibling:null,firstChild:null};
 kids.forEach(function(k,i){if(i)kids[i-1].nextSibling=k;else e.firstChild=k;});return e;}
var card=E("div",[E("p",[T("A Lesbian "),E("i",[T("ferryman")]),T("; the ferrymen.")]),E("p",[T("Lesbian")]),E("p",[T("ferryman of \u00c6gina")])]);
function ask(q,t){return foundRanges([card],q,t).map(function(r){return [r[0].nodeValue.slice(r[1]),r[2].nodeValue.slice(0,r[3])];});}
console.log(JSON.stringify([ask("lesbian ferryman",["lesbian","ferryman"]),ask("aegina lesbian",["aegina","lesbian"])]));
"""
    out = subprocess.run(["node", "-e", FOUND_JS + dom], capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(out.stdout) == [
        [["Lesbian ", "ferryman"]],
        [["\u00c6gina", "ferryman of \u00c6gina"], ["Lesbian ", "A Lesbian"], ["Lesbian", "Lesbian"]]]


def test_a_script_is_left_as_written():
    from wikikit.epub.build import xhtml_doc
    script = "<script>h='<li><div></div></li><li></li>';</script>"
    assert script in xhtml_doc("Search", "<p>a</p>" + script + "<p>b</p>")


def test_every_block_can_be_linked_to():
    from wikikit.epub.pack import number_blocks
    made = number_blocks('<div class="card" id="a1"><p>x</p><p /><tr id="r">y</tr><li class="k">z</li><pre>q</pre></div>')
    assert made == '<div class="card" id="a1"><p id="t1">x</p><p /><tr id="r">y</tr><li id="t2" class="k">z</li><pre>q</pre></div>'


def test_the_passages_a_search_shows():
    """The page's own script, run by Node over a toy article."""
    import json, shutil, subprocess
    from wikikit.epub.fts import DECODER_JS, PASSAGES_JS
    if not shutil.which("node"):
        pytest.skip("needs node")
    dom = """
function T(v){return {nodeType:3,nodeValue:v,nextSibling:null};}
function E(tag,attrs,kids){var e={nodeType:1,localName:tag,nextSibling:null,firstChild:null,getAttribute:function(k){return attrs[k]||null;}};
 kids.forEach(function(k,i){if(i)kids[i-1].nextSibling=k;else e.firstChild=k;});return e;}
var card=E("div",{id:"a1","class":"card"},[
 E("div",{id:"t1"},[T("vol. 1, p. 5, 19 words")]),
 E("div",{id:"t2","class":"body-text"},[
  E("p",{id:"t3"},[T("Ph\u00e6don was no "),E("i",{},[T("ferryman")]),T(".")]),
  E("p",{id:"t4"},[T("The story of the Lesbian "),E("i",{},[T("ferryman")]),T(" & his <oar>.")]),
  E("p",{id:"t5"},[T("A Lesbian; much later, a ferryman. Then "+Array(60).join("so on ")+"an anchor.")]),T("Loose "),E("i",{},[T("text")]),T(" here.")])]);
function ask(q,t){return ftsPassages([card],q,t).map(function(p){return [p.id,p.kind,p.html];});}
console.log(JSON.stringify([ask("Lesbian ferryman",["lesbian","ferryman"]),ask("ferryman lesbian",["ferryman","lesbian"]),
 ask("phaedon oar",["phaedon","oar"]),ask("words",["words"]),ask("lesbian anchor",["lesbian","anchor"]),ask("text here",["text","here"])]));
"""
    out = subprocess.run(["node", "-e", DECODER_JS + PASSAGES_JS + dom], capture_output=True, text=True, encoding="utf-8", check=True)
    phrase, both, apart, meta, far, loose = json.loads(out.stdout)
    assert phrase == [["t4", "phrase", "The story of the <b>Lesbian ferryman</b> &amp; his &lt;oar>."]]
    assert [p[:2] for p in both] == [["t4", "all"], ["t5", "all"]]
    assert apart == [["t3", "some", "<b>Ph\u00e6don</b> was no ferryman."],
                     ["t4", "some", "The story of the Lesbian ferryman &amp; his &lt;<b>oar</b>>."]]
    assert meta == []
    assert loose == [["t5", "phrase", "Loose <b>text here</b>."]]
    assert [p[:2] for p in far] == [["t4", "some"], ["t5", "some"]] and "<b>anchor</b>" in far[1][2]


@pytest.mark.parametrize("link, ref", [
    ("«LN:01-0002-def.json|Marduk|Marduk«/LN»", '<ref target="01-0002-def.xml#a01-0002-def">Marduk</ref>'),
    ("«LN:01-0002-def.json|Greece#history|«I»Greece«/I»«/LN»",
     '<ref target="01-0002-def.xml#section-history"><emph>Greece</emph></ref>'),
    ("«LN:Nowhere|a place«/LN»", "<ref>a place</ref>"),
])
def test_a_ref_prints_the_links_text_and_names_a_place_in_the_other_file(link, ref):
    assert tei._links(link) == ref


@pytest.mark.parametrize("body, holds", [
    ("a«P»«TABLE[cols:1]»«TR»«TD»A. Gateway.«P»B. Chapels.«/TD»«/TR»«/TABLE»«P»b",
     "<row><cell><p>A. Gateway.</p><p>B. Chapels.</p></cell></row>"),
    ("a«FN:one.«P»two.«/FN» b", '<p>a<note place="foot"><p>one.</p><p>two.</p></note> b</p>'),
    ("a«FN:one «SH:x»534.«/SH»two«/FN» b", 'one <seg xml:id="x">534.</seg>two</note> b</p>'),
    ("{{IVERSE:A.«P»B.}IVERSE}", '<hi rendition="#verse">A.<lb/><lb/>B.</hi>'),
    ("«SEC:s|Dairy»«CTR»«SC»Dairy«FN:See x.«/FN»«/SC»«/CTR»«P»text",
     '<head>Dairy<note place="foot">See x.</note></head><p>text</p>'),
])
def test_a_break_inside_a_cell_or_a_note_does_not_tear_it(body, holds):
    out = tei._body_tei(body)
    assert holds in out and "«" not in out


def test_an_equation_keeps_its_number_and_its_type():
    assert tei._inline("«EQN:59»«I»x«/I» = «MATH:y«/MATH»«/EQN»") == (
        '<seg type="equation" n="59" rendition="#center"><emph>x</emph> = <formula notation="TeX">y</formula></seg>')
