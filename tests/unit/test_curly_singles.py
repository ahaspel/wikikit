"""Straight single marks set curly (`Corpus.curly_singles`)."""
import pytest

from wikikit.pipeline.stages.single_quotes import curly_singles


@pytest.mark.parametrize("typed, printed", [
    # a word's own, and a quotation's two
    ("His father's sister, the Royalists' Declaration", "His father’s sister, the Royalists’ Declaration"),
    ("credited with 'strength absolutely free from harshness,' was", "credited with ‘strength absolutely free from harshness,’ was"),
    ("(author of 'Sermons'), 'Essays'; 'Lives.'", "(author of ‘Sermons’), ‘Essays’; ‘Lives.’"),
    ("wrote ‘A Covenant' and 'Prodromos,’ 1665", "wrote ‘A Covenant’ and ‘Prodromos,’ 1665"),
    ("D'Arcy O'Brien of Kirk-o'-Field", "D’Arcy O’Brien of Kirk-o’-Field"),
    # words and years cut at the front
    ("''Hamlet'': whether 'tis nobler; 'Twas in a crowd", "''Hamlet'': whether ’tis nobler; ’Twas in a crowd"),
    ("the '45, and the '49 officers, but '12. A Letter' of Æthelwulf 's", "the ’45, and the ’49 officers, but ‘12. A Letter’ of Æthelwulf ’s"),
    # a mark standing loose
    ("called ' Theses ' and ' Lives '. Then", "called ‘Theses’ and ‘Lives’. Then"),
    ("'The Fisher's Knot '(R.A. 1871); `Steady, John'", "‘The Fisher’s Knot’(R.A. 1871); ‘Steady, John’"),
    ("on 31 May,'for once speak,' M.P.'s", "on 31 May,‘for once speak,’ M.P.’s"),
    # markup looked through
    ("{{sc|Coxe}}'s ''Walpole'', the '[[Notes and Queries]]' and '{{sc|Arthur Brooke}}'",
     "{{sc|Coxe}}’s ''Walpole'', the ‘[[Notes and Queries]]’ and ‘{{sc|Arthur Brooke}}’"),
    ("end.<section end=X/><section begin=Y/>'A Publisher'\n#'A Treatise' 2.&nbsp;'The Legend'",
     "end.<section end=X/><section begin=Y/>‘A Publisher’\n#‘A Treatise’ 2.&nbsp;‘The Legend’"),
    ("{{hwe|cal|'Critical}} Description'", "{{hwe|cal|‘Critical}} Description’"),
    ("the Visitors' Book to 1878' is; ran<noinclude>9|Cobden}}</noinclude> on", "the Visitors’ Book to 1878’ is; ran<noinclude>9|Cobden}}</noinclude> on"),
    ("the '" "a quotation\nover a line in 1850' and", "the ‘a quotation\nover a line in 1850’ and"),
])
def test_a_mark_is_read_by_what_stands_beside_it(typed, printed):
    assert curly_singles(typed) == printed


@pytest.mark.parametrize("text", [
    "lat. 62° 21' N., and long. 128° 12' W., 18° 3' 15\"",
    "''Life'' and '''BOLD''' and '''''both'''''",
    "[[O'Brien, William (DNB00)|O\u2019Brien]] <ref name='a'>x</ref> [[File:King's.png|100px]] {{' \"}}",
    "no marks at all",
])
def test_primes_and_markup_are_left_alone(text):
    assert curly_singles(text) == text


@pytest.mark.parametrize("typed, printed", [
    ("Browning's poem ' Clive ' (1880)", "Browning’s poem ‘Clive’ (1880)"),
    ("his ‘ Botanick Essays ’ formed; ‘ Folly; ’ Celinda", "his ‘Botanick Essays’ formed; ‘Folly;’ Celinda"),
    ("‘Lives of \"Blackwood\" ’), 1858", "‘Lives of \"Blackwood\"’), 1858"),
    ("as ‘The Lady of Lyons ‘ by the first", "as ‘The Lady of Lyons’ by the first"),
    # a ’ that opens, turned about; an apostrophe that begins a word is not
    ("and ’The Bells of England’ (in", "and ‘The Bells of England’ (in"),
    ("Nehemiah ’Hiyun, who was suspected", "Nehemiah ’Hiyun, who was suspected"),
    ("and ’tis said in the king’s name", "and ’tis said in the king’s name"),
    ("began ‘ . . . and so on’", "began ‘ . . . and so on’"),
])
def test_a_space_inside_the_marks_goes_and_a_mark_the_wrong_way_is_turned(typed, printed):
    assert curly_singles(typed) == printed
    assert curly_singles(printed) == printed
