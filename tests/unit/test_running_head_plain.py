"""A running head carries no bold, on the desk or in a page saved from it."""
from wikikit.scan.supplied import framed, page_parts


def test_bold_guide_words_are_plain_and_the_body_is_untouched():
    raw = framed("{{RunningHeader|'''Kittim'''|573|'''Knapp''', Ludwig Friedrich}}", "'''Kittim''' (kit'im).", "", 1)
    head, body, _ = page_parts(raw)
    assert head == "{{RunningHeader|Kittim|573|Knapp, Ludwig Friedrich}}"
    assert body == "'''Kittim''' (kit'im)."
