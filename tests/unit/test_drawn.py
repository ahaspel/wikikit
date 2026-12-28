"""What a page's look says and a download must say otherwise: a diagram made of
cells, a heading on a line of its own, a second place in the book."""
from wikikit.export import tei
from wikikit.export.markdown import body_to_markdown
from wikikit.util.strings import also_printed

L, R, T = "border-left:1px solid", "border-right:1px solid", "border-top:1px solid"
C = "text-align:center"


def td(words="", span=1, *style):
    return f"«TD[colspan:{span}|style:{';'.join(style)}]»{words}«/TD»"


def table(*rows):
    return "«TABLE[cols:12|style:table-layout:fixed]»" + "".join(f"«TR»{''.join(r)}«/TR»" for r in rows) + "«/TABLE»"


TREE = table([td("", 1, "height:0;line-height:0")] * 12,
             [td("Leda", 12, C)],
             [td("", 3), td("", 6, T, L, R), td("", 3)],
             [td("Castor", 6, C), td("Helen", 6, C)])


def test_a_tree_is_drawn():
    assert body_to_markdown(TREE) == ("```text\n"
                                      "          Leda\n"
                                      "      ┌───────────┐\n"
                                      "      │           │\n"
                                      "   Castor      Helen\n```")


def test_a_cell_keeps_its_span_and_its_printed_lines():
    out = tei._tables(TREE)
    assert '<cell cols="6" style="border-top:1px solid;border-left:1px solid;border-right:1px solid">' in out
    assert '<cell cols="6"><p>Castor' in out or '<cell cols="6">Castor' in out


def test_a_centred_heading_does_not_run_into_the_text():
    body = "king of Argos.«DIV[style:x:y]»«CTR»«SC»Supplement«/SC»«/CTR»The twelfth king.«/DIV»"
    assert body_to_markdown(body) == "king of Argos.  \nSupplement  \nThe twelfth king."
    assert body_to_markdown("«I»Noumenius.«/I»«CTR»Supplement«/CTR»") == "*Noumenius.*  \nSupplement"
    alone = "«P»«CTR»Works«/CTR»«P»The first."
    assert body_to_markdown(alone) == "Works\n\nThe first."


def test_a_second_place_is_cited():
    assert also_printed({"also_printed": [{"words": "Supplement", "pages": ["1431", "1432"]}]}) == ["Supplement, pp. 1431–1432"]
    assert also_printed({}) == []
