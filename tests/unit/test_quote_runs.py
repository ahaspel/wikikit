"""Bold and italic marks as MediaWiki pairs them, line by line."""
import pytest

from wikikit.pipeline.stages.quote_runs import _convert_quote_runs


@pytest.mark.parametrize("source, reads", [
    ("''Titus Oates'' and '''BOLD'''", "«I»Titus Oates«/I» and «B»BOLD«/B»"),
    # an italic title that ends in an apostrophe, and the italics after it
    ("in ''Merchant Taylors'''). See ''ib.'' and ''Reg.''",
     "in «I»Merchant Taylors'«/I»). See «I»ib.«/I» and «I»Reg.«/I»"),
    ("the ''Daily Telegraph'''s many", "the «I»Daily Telegraph'«/I»s many"),
    # the odd mark opens: the apostrophe is before the italic
    ("not ('''Fœdera'', iii. 152)", "not ('«I»Fœdera«/I», iii. 152)"),
    # a stray mark later on the line does not cost a headword its bold
    ("'''ague''' (n.), ''n.'' See ''weed", "«B»ague«/B» (n.), «I»n.«/I» See ''weed"),
    # an even number of each is left to pair as it stands
    ("'''A''' ''b'' '''C'''", "«B»A«/B» «I»b«/I» «B»C«/B»"),
])
def test_a_line_pairs_as_mediawiki_pairs_it(source, reads):
    assert _convert_quote_runs(source) == reads


def test_one_line_never_reaches_the_next():
    assert _convert_quote_runs("''Fishmongers'''\n'''WATER'''") == "«I»Fishmongers'«/I»\n«B»WATER«/B»"
