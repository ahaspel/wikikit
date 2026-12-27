"""The engine's own test book: a profile with nothing of any real book's.

No data files, no hooks, no branding — the engine's tests must pass against
it, which is how we know they test the ENGINE and not EB1911.  It has an
address, at a domain's root, because every article link the render writes is
an address on the book's site (`Corpus.root`).  (It is the book
wikikit's own `book.env` names; in a book's repository the engine tests run
under that book instead, and must pass there too.)

`NOT_A_BOOK` exists so the refusal of a non-profile can be tested without
naming a real book's internals.
"""
import dataclasses

from wikikit.corpora import Corpus
from wikikit.xrefs.cues import after, before

BARE = Corpus(
    key="fixture",
    title="Fixture Book",
    scan_name=lambda v: f"Fixture Volume {v:02d}.djvu",
    pages={1: 10, 2: 12},
    raw_dir="fixture",
    derived_dir="data/fixture/derived",
    images_dir="data/fixture/images",
    site="https://fixture.example",
    reference_cues=(*before("(q.v.)"),
                    *after("see", "see also", "cf.", "compare"),
                    *after("q.v.", "q.v. under", "the article", "treated under",
                           "discussed in", small_caps=True)),
)

#: The same book published under a path of its host, as the DNB is.
UNDER_A_PATH = dataclasses.replace(BARE, site="https://host.example/fixture/")

NOT_A_BOOK = {1: 10}

#: The same book signed through one template per contributor, as the DNB is:
#: its declared table says what each prints.
SIGNED = dataclasses.replace(BARE, key="fixture-signed", data_dir="tests/fixture_data",
                             data_files=frozenset({"signatures.json"}))
