"""A word broken over a page prints once, whether or not its first half is there."""
from types import SimpleNamespace

import pytest

from wikikit.pipeline.stages.elements import ElementContext, process_elements
from wikikit.pipeline.stages.preprocess import stream_with_keys


def stream(*texts):
    pages = [SimpleNamespace(volume=1, page_number=i + 1, wikitext=t) for i, t in enumerate(texts)]
    return stream_with_keys(pages, 1)[0]


@pytest.mark.parametrize("before, after", [
    ("after Morland, Richard {{hws|Wil|Wilson}}", "{{hwe|son|Wilson}}, Rowlandson"),
    ("after Morland, Richard<noinclude> {{hws|Wil|Wilson}}</noinclude>", "{{hwe|son|Wilson}}, Rowlandson"),
    ("after Morland, Richard<noinclude> Wil-</noinclude>", "{{hyphenated word end|son|Wilson}}, Rowlandson"),
    ("after Morland, Richard {{hws|s=Wil|e=son}}", "{{hwe|s=Wil|e=son}}, Rowlandson"),
    ("after Morland, Richard {{hws|Wilso|Wilson}}", "{{hwe|<includeonly>-</includeonly>Wilson|Wilson}}, Rowlandson"),
    ("after Morland, Richard {{lps|hws=Wil|hwe=son}}", "{{lpe|hws=Wil|hwe=son}}, Rowlandson"),
])
def test_the_word_prints_once(before, after):
    out = process_elements(stream(before, after), ElementContext(volume=1))
    assert " ".join(out.split()).replace(" ,", ",") == "after Morland, Richard Wilson, Rowlandson"
