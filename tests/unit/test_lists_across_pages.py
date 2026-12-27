"""A numbered list that runs across a page: one list, its items whole, its
numbers the source's."""
from types import SimpleNamespace

import pytest

from wikikit.export.markdown import body_to_markdown
from wikikit.export.tei import _lists
from wikikit.pipeline.stages.elements import ElementContext, process_elements
from wikikit.pipeline.stages.preprocess import stream_with_keys
from wikikit.render.inline import decode_inline


def pages(*texts):
    return [SimpleNamespace(page_number=n, wikitext=t) for n, t in enumerate(texts, 1)]


def stream(*texts):
    return stream_with_keys(pages(*texts))[0]


@pytest.mark.parametrize("before, after, joined", [
    ("# One.\n# Eastern Nations in their", "Medicine, and Arts.\n#<li value=3> Three.", True),
    ("# One.\n# Two, 4to,", '<section begin="X"/>1687.\n# Three.', True),
    ("# One.\n# Two is finished.", "The next paragraph.", False),
    ("# One.\n# Two is finished.", "Yet it goes on.\n#<li value=3> Three.", True),
    ("# One.\n# Two", "# Three.", False),
    ("# One.\n# Two", "'''SMITH''', JOHN", False),
    ("# One.\n# Two", "{{smaller block|[Sources.]}}", False),
    ("No list here, and", "running on.", False),
])
def test_an_item_runs_across_the_page(before, after, joined):
    first = after.split(">")[-1] if after.startswith("<section") else after
    assert (" " + first in stream(before, after)) == joined


def test_the_page_key_still_marks_the_page():
    text, keys, _ = stream_with_keys(pages("# One\n# Two in", "two halves"))
    assert text[keys[1][0]:] == "two halves"


def test_paged_list_templates_are_a_list():
    out = stream("Works:\n{{*!/s}}A.\n{{*!/i}}B in<noinclude>{{*!/e}}</noinclude>",
                 "{{*!/c|2}}two halves.\n{{*!/e}}\nAfter.")
    body = process_elements(out, ElementContext(volume=1))
    assert "«OL»«LI»A.«/LI»«LI»B in two halves.«/LI»«/OL»" in body and "{{" not in body


@pytest.mark.parametrize("source, body", [
    ("#<li value=3> C.\n# D.", "«OL[start:3]»«LI»C.«/LI»«LI»D.«/LI»«/OL»"),
    ("# A.\n#<li value=2> B.", "«OL»«LI»A.«/LI»«LI»B.«/LI»«/OL»"),
    ("<ol start=12><li>L.<li>M.</ol>", "«OL[start:12]»«LI»L.«/LI»«LI»M.«/LI»«/OL»"),
    ('<ol style="list-style-type:upper-roman" start="4"><li>D.</li></ol>', "«OL[type:upper-roman|start:4]»«LI»D.«/LI»«/OL»"),
    ("{{*!/s|2}} B.\n{{*!/i}} C.\n{{*!/e}}", "«OL[start:2]»«LI»B.«/LI»«LI»C.«/LI»«/OL»"),
    ("<ol start=1><li>A.</ol>", "«OL»«LI»A.«/LI»«/OL»"),
])
def test_a_list_keeps_the_number_it_starts_at(source, body):
    assert process_elements(source, ElementContext(volume=1)).strip() == body


def test_the_number_reaches_every_edition():
    body = "«OL[start:3]»«LI»C.«/LI»«LI»D.«/LI»«/OL»"
    assert "3. C.\n4. D." in body_to_markdown(body)
    assert _lists(body) == '<list type="ordered"><item n="3">C.</item><item>D.</item></list>'
    assert '<ol start="3"><li>C.' in decode_inline(body)
